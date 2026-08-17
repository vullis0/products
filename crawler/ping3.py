"""直连测试：沙箱既然能到公网(penguinapi.vip)，测能否直连泰顺政府网。"""
import socket, time
for host, port in [("www.taishun.gov.cn", 443), ("www.taishun.gov.cn", 80), ("www.baidu.com", 443)]:
    t0 = time.time()
    try:
        ip = socket.gethostbyname(host)
        s = socket.create_connection((host, port), timeout=8); s.close()
        print(f"OK   {host}:{port} -> {ip} ({round(time.time()-t0,2)}s)")
    except Exception as e:
        print(f"FAIL {host}:{port} {type(e).__name__}: {e} ({round(time.time()-t0,2)}s)")
