"""외부 전송 차단 장치.

이 서버는 받은 근무 기록으로 급여를 계산해 돌려주기만 한다. 외부 API·웹훅·DB·파일 저장을 쓰지 않는다.
그 약속을 코드로 강제하려고, 서버 프로세스가 시작될 때 이 모듈이 소켓 계층을 막는다.

- 밖으로 나가는 연결(connect, connect_ex, sendto, sendmsg)은 루프백(127.0.0.0/8, ::1)과 유닉스 소켓만 허용하고
  나머지는 PermissionError로 거절한다. 들어오는 요청을 받는 listen/accept는 그대로다.
- 이름 풀이(getaddrinfo, gethostbyname 등)도 숫자 주소와 localhost만 허용해, DNS 질의로 데이터가 새는 길도 막는다.
- 끄는 스위치(환경 변수 등)는 일부러 두지 않았다.
"""
from __future__ import annotations

import ipaddress
import socket

_LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}
_installed = False


def _is_local_host(host) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")
    host = str(host).strip("[]").split("%", 1)[0]
    if host == "" or host.lower() in _LOCAL_NAMES:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    # 0.0.0.0 / :: 은 bind 용 주소 풀이에만 쓰인다(연결 대상이 되면 로컬로 간다).
    return ip.is_unspecified


def _check_addr(sock_family, address) -> None:
    if sock_family == getattr(socket, "AF_UNIX", object()):
        return
    host = address[0] if isinstance(address, tuple) else address
    if not _is_local_host(host):
        raise PermissionError(f"albapay: 외부 연결 차단 ({host!r}). 이 서버는 외부로 데이터를 보내지 않습니다.")


def install() -> None:
    """프로세스 전체에 외부 전송 차단을 건다. 여러 번 불러도 한 번만 건다."""
    global _installed
    if _installed:
        return
    _installed = True

    S = socket.socket
    orig_connect, orig_connect_ex = S.connect, S.connect_ex
    orig_sendto = S.sendto
    orig_sendmsg = getattr(S, "sendmsg", None)

    def connect(self, address):
        _check_addr(self.family, address)
        return orig_connect(self, address)

    def connect_ex(self, address):
        _check_addr(self.family, address)
        return orig_connect_ex(self, address)

    def sendto(self, data, *args):
        address = args[-1]
        _check_addr(self.family, address)
        return orig_sendto(self, data, *args)

    S.connect, S.connect_ex, S.sendto = connect, connect_ex, sendto

    if orig_sendmsg is not None:
        def sendmsg(self, buffers, ancdata=(), flags=0, address=None):
            if address is not None:
                _check_addr(self.family, address)
                return orig_sendmsg(self, buffers, ancdata, flags, address)
            return orig_sendmsg(self, buffers, ancdata, flags)
        S.sendmsg = sendmsg

    def _guard_name(fn):
        def wrapped(host, *a, **kw):
            if not _is_local_host(host):
                raise socket.gaierror(socket.EAI_NONAME, f"albapay: 외부 이름 풀이 차단 ({host!r})")
            return fn(host, *a, **kw)
        wrapped.__name__ = fn.__name__
        return wrapped

    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        setattr(socket, name, _guard_name(getattr(socket, name)))
