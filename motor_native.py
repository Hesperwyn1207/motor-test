"""Original-timestamp scheduling with asynchronous ACK liveness monitoring.

COMMAND_ACK does not identify individual samples. Counts are monitored, not
represented as proof that a particular sample reached a physical ESC.
"""
from collections import deque
import time


def run_native(plan, send, receive, check, record, output, *, clock=time.monotonic,
               sleep=time.sleep, started=None, ack_timeout=.35):
    started = clock() if started is None else started
    outstanding = deque()
    sent = accepted = 0
    last_display = -1.0

    def poll():
        nonlocal accepted
        check()
        for _ in range(64):
            message = receive(0)
            if message is None:
                break
            if message.get_type() != 'COMMAND_ACK' or message.command != 310:
                continue
            record('ACK', message.to_dict())
            if message.result != 0:
                raise RuntimeError(f'飞控拒绝原始时间戳回放 result={message.result}')
            if outstanding:
                outstanding.popleft()
                accepted += 1
            record('REPLAY_ACK', {'received_s': clock()-started, 'sent_count': sent,
                                  'accepted_count': accepted, 'outstanding_count': len(outstanding),
                                  'per_sample_match': False})
        if outstanding and clock()-outstanding[0] > ack_timeout:
            raise RuntimeError('原始时间戳回放未及时收到指令确认，已中止')

    def wait(deadline):
        while clock() < deadline:
            poll()
            remaining = deadline-clock()
            if remaining > 0:
                sleep(min(.0005, remaining))

    record('REPLAY_ACK_POLICY', {'mode': 'async_counts', 'timeout_s': ack_timeout,
                                 'per_sample_match': False, 'no_catchup': True})
    for index, (offset, value) in enumerate(zip(plan.offsets, plan.values)):
        due = started+float(offset)
        wait(due)
        poll()
        now = clock()
        lag = now-due
        # Abort before sending a backlog. Do not silently skip source points,
        # stretch the timeline, or send a burst of late historical commands.
        next_due = (started+float(plan.offsets[index+1]) if index+1 < len(plan.offsets)
                    else started+plan.duration)
        if lag > .02 or now > next_due+1e-6:
            raise RuntimeError(f'原始时间戳回放跟不上日志时序（落后{lag*1000:.2f}毫秒），已中止；请改用固定频率或飞控端回放')
        check()
        outstanding.append(now)
        send(float(value), .5)
        sent += 1
        record('REPLAY_SAMPLE', {'index': index, 'scheduled_s': float(offset),
                                'log_s': plan.start+float(offset), 'sent_s': now-started,
                                'lag_s': lag, 'ack_s': None, 'ack_policy': 'async_counts',
                                'value': float(value)})
        if now-started-last_display >= .05 or index == len(plan.offsets)-1:
            output(float(value))
            last_display = now-started
        poll()
    wait(started+plan.duration)
    poll()
    if outstanding:
        raise RuntimeError(f'选段结束时仍缺少{len(outstanding)}个指令确认，已停止；请检查链路与日志中的ACK记录')
    record('REPLAY_TIMING_SUMMARY', {'mode': 'native', 'sent_count': sent,
                                     'accepted_count': accepted, 'duration_s': clock()-started})
