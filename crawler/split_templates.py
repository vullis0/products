"""把泰顺官方文书模板 docx 拆成 12 个独立模板文件，存 server/templates/ 作为答复函生成依据。"""
import os, re, mammoth

SRC = "/workspace/inbox/20231008 泰顺县依申请公开政府信息文书模板.docx"
OUT = "/workspace/products/taishun-ysgk/server/templates"
os.makedirs(OUT, exist_ok=True)

with open(SRC, "rb") as f:
    text = mammoth.extract_raw_text(f).value
lines = [l.rstrip() for l in text.split("\n")]

# 12 个模板的 bare 标题（正文里独占一行）
TITLES = ["政府信息公开申请收件回执", "不予受理告知书", "补正通知书", "征求第三方意见函",
          "协助查询函", "征求相关行政机关意见函", "延期答复告知书", "答复函",
          "依申请公开政府信息处理单1", "依申请公开政府信息处理单2"]
TSET = set(TITLES)

# 正文起点：第一处 bare "政府信息公开申请收件回执"（目录里是 "1.收件回执\t页码"，不 bare）
body_start = next(i for i, l in enumerate(lines) if l.strip() == "政府信息公开申请收件回执")

# 顺序扫描，命中 bare 标题即为新段起点；答复函看后续行判变体
sections = []
chuli_n = 0
for i in range(body_start, len(lines)):
    s = lines[i].strip()
    is_chuli = "依申请公开政府信息处理单" in s
    if s in TSET or is_chuli:
        title = s
        if s == "答复函":  # 变体：不予公开/可以公开/无法提供
            nxt = " ".join(lines[i + 1:i + 4])
            for v in ("不予公开", "可以公开", "无法提供"):
                if v in nxt:
                    title = f"答复函（{v}）"
                    break
        if is_chuli:
            chuli_n += 1
            title = f"依申请公开政府信息处理单{chuli_n}"
        sections.append((i, title))

# 相邻起点之间切片
FILES = {
    "政府信息公开申请收件回执": "01_收件回执",
    "不予受理告知书": "02_不予受理告知书",
    "补正通知书": "03_补正通知书",
    "征求第三方意见函": "04_征求第三方意见函",
    "协助查询函": "05_协助查询函",
    "征求相关行政机关意见函": "06_征求相关行政机关意见函",
    "延期答复告知书": "07_延期答复告知书",
    "答复函（不予公开）": "08_答复函_不予公开",
    "答复函（可以公开）": "09_答复函_可以公开",
    "答复函（无法提供）": "10_答复函_无法提供",
    "依申请公开政府信息处理单1": "11_处理单1",
    "依申请公开政府信息处理单2": "12_处理单2",
}
manifest = []
for idx, (start, title) in enumerate(sections):
    end = sections[idx + 1][0] if idx + 1 < len(sections) else len(lines)
    body = "\n".join(l for l in lines[start:end]).strip()
    body = re.sub(r"\n{3,}", "\n\n", body)
    fname = FILES.get(title, f"{idx:02d}_{title}")
    path = os.path.join(OUT, fname + ".txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    manifest.append((fname, title, len(body)))
    print(f"  {fname}.txt  ← {title}  ({len(body)}字)")

with open(os.path.join(OUT, "_full.txt"), "w", encoding="utf-8") as f:
    f.write(text)
print(f"\n共拆 {len(sections)} 个模板 + _full.txt 存到 {OUT}")
