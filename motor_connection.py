"""Validated serial/UDP connections for motor test 4.1."""
from dataclasses import dataclass, asdict
import ipaddress
import socket

VERSION = '4.1'


def udp_port(value, label):
    try:
        port = int(str(value).strip())
    except (ValueError, TypeError):
        raise ValueError(f'{label}请输入1—65535的整数') from None
    if not 1 <= port <= 65535:
        raise ValueError(f'{label}必须在1—65535之间')
    return port


def ipv4(value, label, allow_any=False, optional=False):
    value = str(value).strip()
    if optional and not value:
        return ''
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        raise ValueError(f'{label}请输入IPv4地址，例如192.168.1.10') from None
    if address.is_multicast or str(address) == '255.255.255.255' or (address.is_unspecified and not allow_any):
        raise ValueError(f'{label}请填写单台设备地址，不使用广播或组播地址')
    return str(address)


@dataclass(frozen=True)
class ConnectionConfig:
    transport: str
    serial_port: str = ''
    udp_mode: str = 'direct'
    local_ip: str = '0.0.0.0'
    local_port: int = 14550
    remote_ip: str = ''
    remote_port: int = 14550

    @classmethod
    def serial(cls, port):
        port = str(port).strip()
        # Never interpret an endpoint or filename from the serial selection.
        if not port.upper().startswith('COM') or not port[3:].isdigit() or int(port[3:]) < 1:
            raise ValueError('请选择有效的COM串口')
        return cls('serial', serial_port=port.upper())

    @classmethod
    def udp(cls, mode, local_ip, local_port, remote_ip='', remote_port=14550):
        if mode not in ('direct', 'listen'):
            raise ValueError('请选择UDP直连或等待飞控上报')
        return cls('udp', udp_mode=mode,
                   local_ip=ipv4(local_ip, '电脑绑定IP', allow_any=True),
                   local_port=udp_port(local_port, '电脑监听端口'),
                   remote_ip=ipv4(remote_ip, '飞控IP', optional=mode == 'listen'),
                   remote_port=udp_port(remote_port, '飞控UDP端口') if mode == 'direct' else 0)

    def describe(self):
        if self.transport == 'serial':
            return f'USB串口 {self.serial_port} / 115200'
        peer = f'{self.remote_ip}:{self.remote_port}' if self.udp_mode == 'direct' else (self.remote_ip or '首个PX4来源')
        return f'UDP {self.local_ip}:{self.local_port} → {peer}'

    def to_dict(self):
        return asdict(self)


def open_connection(config):
    from pymavlink import mavutil
    if config.transport == 'serial':
        return mavutil.mavlink_connection(config.serial_port, baud=115200,
                                         source_system=245, source_component=190)
    if config.transport != 'udp':
        raise ValueError('不支持的连接方式')

    class LockedUDP(mavutil.mavfile):
        """One local port and one peer; never broadcast motor commands."""
        def __init__(self):
            self.port = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                    self.port.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                self.port.bind((config.local_ip, config.local_port))
                self.port.setblocking(False)
            except OSError as error:
                self.port.close()
                raise OSError(f'UDP绑定失败：{config.local_ip}:{config.local_port}。'
                              '请检查本机IP、端口是否被QGC/其他程序占用。' + str(error)) from error
            self.peer = (config.remote_ip, config.remote_port) if config.udp_mode == 'direct' else None
            self.last_address = None
            super().__init__(self.port.fileno(), config.describe(), source_system=245, source_component=190)

        def recv(self, n=None):
            try:
                data, address = self.port.recvfrom(65535)
            except BlockingIOError:
                return b''
            except ConnectionResetError:
                return b''
            if self.peer is not None and address != self.peer:
                return b''
            if config.remote_ip and address[0] != config.remote_ip:
                return b''
            # Do not assemble an incomplete frame across different endpoints.
            if self.peer is None and self.last_address is not None and address != self.last_address:
                self.mav = mavutil.mavlink.MAVLink(self, srcSystem=self.source_system,
                                                  srcComponent=self.source_component)
                self.mav.robust_parsing = True
            self.last_address = address
            return data

        def lock_peer(self):
            if self.peer is None:
                if self.last_address is None:
                    raise RuntimeError('尚未收到飞控网络地址')
                self.peer = self.last_address
            return self.peer

        def write(self, data):
            if self.peer is None:
                return 0  # Listen mode waits for a validated PX4 heartbeat.
            return self.port.sendto(bytes(data), self.peer)

        def close(self):
            self.port.close()

    return LockedUDP()
