"""USB PX4 single-motor actuator test. Run --help first. No arming or parameter changes."""
import argparse, csv, datetime, math, time
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port', help='Windows serial port, e.g. COM7')
    p.add_argument('--list-ports', action='store_true')
    p.add_argument('--motor', type=int, choices=range(1, 5), default=1)
    p.add_argument('--low', type=float, default=0.10)
    p.add_argument('--high', type=float, default=0.15)
    p.add_argument('--low-seconds', type=float, default=2.0)
    p.add_argument('--high-seconds', type=float, default=0.5)
    p.add_argument('--execute', action='store_true', help='Actually send motor commands')
    a = p.parse_args()
    if not all(math.isfinite(v) for v in [a.low,a.high,a.low_seconds,a.high_seconds]):
        p.error('Values must be finite')
    if not (0 <= a.low <= 1 and 0 <= a.high <= 1):
        p.error('Output must be in [0,1]')
    if not (a.low_seconds > 0 and a.high_seconds > 0):
        p.error('Durations must be positive; no preset maximum')
    from serial.tools import list_ports
    if a.list_ports:
        for port in list_ports.comports(): print(port.device, port.description)
        return
    if not a.port: p.error('--port is required')
    print(f'Motor {a.motor}: {a.low} for {a.low_seconds}s -> {a.high} for {a.high_seconds}s')
    if not a.execute:
        print('Preview only. Add --execute to connect and send commands.'); return
    if input('Confirm mapped motor, secure test stand, independent power cutoff. Type RUN: ') != 'RUN':
        return
    from pymavlink import mavutil
    m = mavutil.mavlink_connection(a.port, baud=115200, source_system=245, source_component=190)
    command = mavutil.mavlink.MAV_CMD_ACTUATOR_TEST
    fn = 1000 + 101 + a.motor - 1  # PX4 output function Motor1=101; MAVLink function=1101
    logpath = Path(__file__).parent / ('motor_test_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.csv')
    start = time.monotonic()
    with logpath.open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f); writer.writerow(['elapsed_s','kind','detail']); f.flush()
        def log(kind,detail):
            writer.writerow([f'{time.monotonic()-start:.6f}',kind,detail]);f.flush()
        target=None; last_hb=0; touched=False
        def receive(timeout):
            nonlocal last_hb
            msg=m.recv_match(blocking=True,timeout=timeout)
            if msg is None:return None
            if target and (msg.get_srcSystem(),msg.get_srcComponent()) != target:return None
            if msg.get_type()=='HEARTBEAT':
                last_hb=time.monotonic()
                if msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED:
                    raise RuntimeError('Vehicle became armed; aborting')
            elif msg.get_type() in ['STATUSTEXT','BATTERY_STATUS','SYS_STATUS','ESC_STATUS','ESC_TELEMETRY_1_TO_4','SERVO_OUTPUT_RAW']:
                log(msg.get_type(),msg.to_dict())
            return msg
        def send(value,timeout):
            m.mav.command_long_send(target[0],target[1],command,0,value,timeout,0,0,fn,0,0)
            log('SEND',f'value={value}, timeout={timeout}, function={fn}')
        def update(value):
            if time.monotonic()-last_hb>2.5:raise RuntimeError('Heartbeat stale')
            send(value,0.5)
            deadline=time.monotonic()+0.35
            while time.monotonic()<deadline:
                msg=receive(min(0.02,max(0,deadline-time.monotonic())))
                if msg and msg.get_type()=='COMMAND_ACK' and msg.command==command:
                    log('ACK',msg.to_dict())
                    if msg.result!=mavutil.mavlink.MAV_RESULT_ACCEPTED:
                        raise RuntimeError(f'Actuator command rejected: result={msg.result}')
                    return
            raise RuntimeError('No actuator ACK in 0.35s; aborting without retry')
        try:
            print('Waiting for PX4 heartbeat...')
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                hb=m.recv_match(type='HEARTBEAT',blocking=True,timeout=0.5)
                if hb and hb.autopilot==mavutil.mavlink.MAV_AUTOPILOT_PX4:
                    target=(hb.get_srcSystem(),hb.get_srcComponent());last_hb=time.monotonic()
                    if hb.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED:
                        raise RuntimeError('Must be disarmed; program never arms vehicle')
                    break
            if target is None:raise RuntimeError('No PX4 heartbeat')
            log('TARGET',target)
            for remaining in range(5,0,-1):
                print(f'Start in {remaining}s; Ctrl+C cancels')
                until=time.monotonic()+1
                while time.monotonic()<until: receive(0.05)
            for label,value,duration in [('LOW',a.low,a.low_seconds),('HIGH',a.high,a.high_seconds)]:
                print(label,value);log('PHASE',label)
                phase_start=time.monotonic();next_send=phase_start
                while time.monotonic()-phase_start<duration:
                    if time.monotonic()>=next_send:
                        touched=True;update(value);next_send=time.monotonic()+0.10
                    else:receive(0.01)
            print('Sequence finished')
        except KeyboardInterrupt:
            print('Cancelled')
        except Exception as e:
            log('ERROR',str(e));print('ABORT:',e)
        finally:
            if touched and target:
                # NaN requests disarmed output; zero may still spin motor.
                for value,timeout in [(float('nan'),0.5),(float('nan'),0.0)]:
                    try:send(value,timeout);time.sleep(0.05)
                    except Exception:pass
                print('Stop/release requested; verify motor stopped. Use cutoff if necessary.')
            m.close();print('Log:',logpath)

if __name__=='__main__':main()
