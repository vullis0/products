"""测真实域名 ts.gov.cn 连通性。"""
import socket, time
for host, port in [("www.ts.gov.cn", 443), ("www.ts.gov.cn", 80)]:
    t0 = time.time()
    try:
        ip = socket.gethostbyname(host)
        s = socket.create_connection((host, port), timeout=8); s.close()
        print(f"OK   {host}:{port} -> {ip} ({round(time.time()-t0,2)}s)")
    except Exception as e:
        print(f"FAIL {host}:{port} {type(e).__name__}: {e} ({round(time.time()-t0,2)}s)")
