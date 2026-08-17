"""测大模型接口连通性：penguinapi.vip 是否可达（只测 TCP/DNS，不发计费请求）。"""
import socket, time, ssl

for host, port in [("penguinapi.vip", 443), ("tool.deepbe.cn", 8082)]:
    t0 = time.time()
    try:
        ip = socket.gethostbyname(host)
        s = socket.create_connection((host, port), timeout=8)
        s.close()
        print(f"OK   {host}:{port} -> {ip}  ({round(time.time()-t0,2)}s)")
    except Exception as e:
        print(f"FAIL {host}:{port}  {type(e).__name__}: {e}  ({round(time.time()-t0,2)}s)")
