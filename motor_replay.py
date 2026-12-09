"""ULog extraction and immutable single-channel replay plans (no hardware I/O)."""
from dataclasses import dataclass
from pathlib import Path
import math
import re
import numpy as np


@dataclass(frozen=True)
class MotorTrack:
    label: str
    topic: str
    instance: int
    channel: int
    kind: str
    times: np.ndarray
    values: np.ndarray
    armed_known: bool

    @property
    def sample_hz(self):
        dt = np.diff(self.times)
        return 1 / float(np.median(dt[dt > 0])) if np.any(dt > 0) else 0.0

    @property
    def end(self):
        tail = min(0.2, 1 / self.sample_hz) if self.sample_hz else 0.05
        return float(self.times[-1]) + tail


@dataclass(frozen=True)
class FlightLog:
    path: str
    tracks: tuple
    parameters: dict
    warnings: tuple
    firmware: str
    dropouts: tuple


@dataclass(frozen=True)
class RawConversion:
    minimum: float = 1000.0
    maximum: float = 2000.0
    stop: float = 1000.0
    thrust_factor: float = 0.0

    def validate(self):
        if not all(math.isfinite(x) for x in (self.minimum, self.maximum, self.stop, self.thrust_factor)):
            raise ValueError('原始输出换算参数必须为有限数值')
        if self.maximum <= self.minimum or self.stop > self.minimum:
            raise ValueError('换算要求：停机阈值 ≤ 有效下端 < 有效上端')
        if not 0 <= self.thrust_factor <= 1:
            raise ValueError('THR_MDL_FAC必须在0—1之间')


@dataclass(frozen=True)
class ReplayPlan:
    path: str
    source: str
    start: float
    end: float
    hz: float
    offsets: np.ndarray
    values: np.ndarray
    source_peak: float
    replay_peak: float
    source_hz: float
    conversion: object
    log_thrust_factor: object = None
    timing: str = 'fixed'
    initial_hold: bool = False

    @property
    def duration(self):
        return self.end - self.start

    @property
    def timing_label(self):
        return '原始时间戳' if self.timing == 'native' else f'固定频率 {self.hz:g}Hz'

    def metadata(self):
        intervals = np.diff(self.offsets)
        return {'file': self.path, 'source': self.source, 'start_s': self.start,
                'end_s': self.end, 'duration_s': self.duration, 'replay_hz': self.hz,
                'timing': self.timing, 'initial_hold': self.initial_hold,
                'min_interval_s': float(np.min(intervals)) if len(intervals) else None,
                'max_interval_s': float(np.max(intervals)) if len(intervals) else None,
                'source_hz': self.source_hz, 'source_peak': self.source_peak,
                'replay_peak': self.replay_peak, 'samples': len(self.values),
                'log_THR_MDL_FAC': self.log_thrust_factor,
                'raw_conversion': vars(self.conversion) if self.conversion else None}


def _freeze(values):
    array = np.asarray(values, dtype=np.float64).copy()
    array.setflags(write=False)
    return array


def _ordered(times, values):
    times = np.asarray(times, dtype=np.float64)
    values = np.asarray(values, dtype=np.float64)
    good = np.isfinite(times)
    times, values = times[good], values[good]
    order = np.argsort(times, kind='stable')
    times, values = times[order], values[order]
    keep = np.r_[times[1:] != times[:-1], True] if len(times) else np.array([], dtype=bool)
    return times[keep], values[keep]


def load_flight_log(path):
    from pyulog import ULog
    path = Path(path).resolve()
    if path.suffix.lower() != '.ulg':
        raise ValueError('请选择.ulg格式的PX4飞行日志')
    with path.open('rb') as stream:
        log = ULog(stream, message_name_filter_list=[
            'actuator_motors', 'actuator_outputs', 'actuator_armed', 'vehicle_status'])
    if log.file_corruption:
        raise ValueError('日志存在损坏或无法解析的记录，不能用于动力回放')
    origin = log.start_timestamp
    datasets = [d for d in log.data_list if 'timestamp' in d.data and len(d.data['timestamp'])]
    if not datasets:
        raise ValueError('日志没有可用的电机记录')
    if not origin:
        origin = min(int(d.data['timestamp'][0]) for d in datasets)
    arm = next((d for d in datasets if d.name == 'actuator_armed' and d.multi_id == 0 and 'armed' in d.data), None)
    if arm is None:
        arm = next((d for d in datasets if d.name == 'vehicle_status' and d.multi_id == 0 and 'arming_state' in d.data), None)
    arm_times = arm_values = None
    if arm is not None:
        states = arm.data['armed'] if 'armed' in arm.data else np.asarray(arm.data['arming_state']) == 2
        arm_times, arm_values = _ordered((np.asarray(arm.data['timestamp'], dtype=np.float64) - origin) / 1e6, states)
        if not len(arm_times):
            arm_times = arm_values = None
    warnings = []
    if arm_times is None:
        warnings.append('日志缺少解锁状态；只能确认记录的指令，不能据此确认实际转动。')
    tracks = []
    primary = [d for d in datasets if d.name == 'actuator_motors']
    selected = primary if primary else [d for d in datasets if d.name == 'actuator_outputs']
    kind = 'normalized' if primary else 'raw'
    field = 'control' if primary else 'output'
    for data in selected:
        base_times = (np.asarray(data.data['timestamp'], dtype=np.float64) - origin) / 1e6
        keys = sorted((key for key in data.data if re.fullmatch(field + r'\[\d+\]', key)),
                      key=lambda key: int(key.split('[')[1][:-1]))
        for key in keys:
            channel = int(key.split('[')[1][:-1])
            times, values = _ordered(base_times, data.data[key])
            if kind == 'raw' and 'noutputs' in data.data:
                _, noutputs = _ordered(base_times, data.data['noutputs'])
                values = np.where(channel < noutputs, values, np.nan)
            if not len(times) or not np.any(np.isfinite(values)):
                continue
            if kind == 'raw' and not np.any(np.abs(values[np.isfinite(values)]) > 0):
                continue
            if arm_times is not None:
                # Preserve disarm edges even if there is no motor message at that exact time.
                changes = arm_times[np.r_[True, arm_values[1:] != arm_values[:-1]]]
                merged = np.union1d(times, changes[(changes >= times[0]) & (changes <= times[-1])])
                values = values[np.searchsorted(times, merged, side='right') - 1]
                times = merged
                armed_index = np.searchsorted(arm_times, times, side='right') - 1
                armed = (armed_index >= 0) & (arm_values[np.maximum(armed_index, 0)] != 0)
                values = np.where(armed, values, np.nan)
            label = (f'Motor {channel + 1} · actuator_motors#{data.multi_id}' if primary else
                     f'输出通道 {channel + 1} · actuator_outputs#{data.multi_id}（需换算）')
            tracks.append(MotorTrack(label, data.name, data.multi_id, channel, kind,
                                     _freeze(times), _freeze(values), arm_times is not None))
    if not tracks:
        raise ValueError('没有逐电机归一化指令或可换算的actuator_outputs；姿态/总推力不能当作单电机指令')
    if kind == 'raw':
        warnings.append('仅发现原始输出：不能自动判定PWM/DShot单位，必须核对原始范围和停机阈值后换算。')
    relevant = ('THR_MDL_FAC', 'PWM_MAIN_', 'PWM_AUX_', 'DSHOT_')
    if any(any(name.startswith(prefix) for prefix in relevant) for _, name, _ in log.changed_parameters):
        warnings.append('日志中电机相关参数发生过变化；回放前须核对所选时间段的参数。')
    dropouts = tuple(((d.timestamp - origin) / 1e6, d.duration / 1000) for d in log.dropouts)
    if dropouts:
        warnings.append(f'日志包含{len(dropouts)}处丢包记录，选段中超过0.5秒的丢包将阻止回放。')
    warnings.append('数据是控制指令，不是实测转速；新旧电压、电调、协议和推力模型不一致时，动力响应不会相同。')
    return FlightLog(str(path), tuple(tracks), dict(log.initial_parameters), tuple(warnings),
                     str(log.msg_info_dict.get('ver_sw', '未记录固件版本')), dropouts)


def normalized_values(track, conversion=None):
    values = np.array(track.values, copy=True)
    if track.kind == 'normalized':
        return values
    if conversion is None:
        raise ValueError('该通道是原始输出，请确认单位并填写有效下端、上端、停机阈值和推力模型系数')
    conversion.validate()
    stopped = np.isfinite(values) & (values <= conversion.stop)
    active = np.isfinite(values) & ~stopped
    if np.any(active & ((values < conversion.minimum) | (values > conversion.maximum))):
        raise ValueError('存在超出有效范围的原始输出；请核对单位、端点和停机阈值，不能直接夹紧后回放')
    x = (values - conversion.minimum) / (conversion.maximum - conversion.minimum)
    values = conversion.thrust_factor * x * x + (1 - conversion.thrust_factor) * x
    values[stopped] = np.nan
    return values


def build_plan(log, track, start, end, hz, cap, conversion=None, timing='fixed'):
    if timing not in ('fixed', 'native'):
        raise ValueError('请选择固定频率或原始时间戳回放')
    start, end, cap = map(float, (start, end, cap))
    hz = track.sample_hz if timing == 'native' else float(hz)
    if not all(math.isfinite(x) for x in (start, end, hz, cap)):
        raise ValueError('回放设置必须为有限数值')
    if not 0 <= cap <= 1 or (timing == 'fixed' and hz not in (10, 20, 50, 100)):
        raise ValueError('请选择10/20/50/100Hz，输出上限须在0—1之间')
    if start < track.times[0] - 1e-6 or end > track.end + 1e-6 or end <= start:
        raise ValueError(f'选段必须位于{track.times[0]:.6f}—{track.end:.6f}秒内，结束时间须大于开始时间')
    values = normalized_values(track, conversion)
    first = max(0, int(np.searchsorted(track.times, start, side='right')) - 1)
    last = int(np.searchsorted(track.times, end, side='left'))
    selected = values[first:max(first + 1, last)]
    if np.any(np.isinf(selected)) or np.any(np.isfinite(selected) & ((selected < -1e-6) | (selected > 1 + 1e-6))):
        raise ValueError('所选段含负向或超出0—1的指令；当前单电机回放不支持反转或越界数据')
    active = selected[np.isfinite(selected)]
    if not len(active) or not np.any(active > 0):
        raise ValueError('所选段没有正向电机指令，请重新选择电机或时间段')
    peak = float(np.max(active))
    if peak > cap + 1e-6:
        raise ValueError(f'日志选段峰值{peak:.4f}超过当前输出上限{cap:.4f}；请选择其他时间段或在核对台架后手动调整上限，不会自动削顶')
    gaps = np.diff(track.times)
    bad_gaps = (gaps > 0.5 + 1e-6) & (track.times[:-1] < end) & (track.times[1:] > start)
    if np.any(bad_gaps):
        raise ValueError('选段存在超过0.5秒的数据空档，不能用旧值填补后回放')
    if any(duration > 0.5 and t < end and t + duration > start for t, duration in log.dropouts):
        raise ValueError('选段存在超过0.5秒的日志丢包，请缩小范围')
    if timing == 'native':
        # Keep every source time and its exact associated value. Looking the
        # value up again after subtracting/re-adding start can round backwards.
        inside = np.flatnonzero((track.times > start) & (track.times < end))
        offsets = np.r_[0.0, track.times[inside] - start]
        indexes = np.r_[first, inside]
    else:
        offsets = np.arange(0, end - start, 1 / hz, dtype=np.float64)
        indexes = np.maximum(0, np.searchsorted(track.times, start + offsets, side='right') - 1)
    sampled = values[indexes]
    sampled = np.where(np.isfinite(sampled), np.clip(sampled, 0, 1), np.nan)
    if not np.any(np.isfinite(sampled) & (sampled > 0)):
        raise ValueError('所选频率漏掉了全部正向指令，请提高回放频率或调整时间段')
    return ReplayPlan(log.path, track.label, start, end, hz, _freeze(offsets), _freeze(sampled),
                      peak, float(np.nanmax(sampled)), track.sample_hz, conversion,
                      log.parameters.get('THR_MDL_FAC'), timing,
                      bool(timing == 'native' and start > track.times[first] + 1e-9))


def export_plan(plan, path):
    import csv
    with Path(path).open('w', newline='', encoding='utf-8-sig') as file:
        writer = csv.writer(file)
        writer.writerow(['relative_s', 'log_s', 'normalized_command', 'action', 'source', 'timing'])
        for offset, value in zip(plan.offsets, plan.values):
            writer.writerow([f'{offset:.6f}', f'{plan.start + offset:.6f}',
                             f'{value:.8f}' if math.isfinite(value) else '',
                             'control' if math.isfinite(value) else 'stop', plan.source, plan.timing])
