"""서버 프로세스가 외부로 연결·이름 풀이를 못 하는지 확인(루프백은 허용)."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROBE = r'''
import socket, sys
from albapay import egress_guard
egress_guard.install()
out = []
for host in ("8.8.8.8", "1.1.1.1", "2001:4860:4860::8888"):
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    s = socket.socket(fam, socket.SOCK_STREAM)
    try:
        s.connect((host, 443)); out.append("connect-open:" + host)
    except PermissionError:
        out.append("connect-blocked")
    finally:
        s.close()
u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    u.sendto(b"x", ("8.8.8.8", 53)); out.append("udp-open")
except PermissionError:
    out.append("udp-blocked")
u.close()
try:
    socket.getaddrinfo("example.com", 443); out.append("dns-open")
except socket.gaierror:
    out.append("dns-blocked")
try:
    import urllib.request; urllib.request.urlopen("https://example.com", timeout=3); out.append("http-open")
except Exception:
    out.append("http-blocked")
# 루프백은 허용: 로컬 소켓 서버에 연결
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
c = socket.create_connection(("127.0.0.1", srv.getsockname()[1])); c.close(); srv.close()
socket.getaddrinfo("localhost", 80)
out.append("loopback-ok")
print(" ".join(out))
'''


def test_egress_blocked_loopback_allowed():
    r = subprocess.run([sys.executable, "-c", PROBE], cwd=HERE, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    words = r.stdout.split()
    assert words.count("connect-blocked") == 3
    assert {"udp-blocked", "dns-blocked", "http-blocked", "loopback-ok"} <= set(words)
    assert not any(w.endswith("-open") or w.startswith("connect-open") for w in words)
