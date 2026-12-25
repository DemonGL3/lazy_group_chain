import re
import urllib.request

UPSTREAM_URL = "https://johnshall.github.io/Shadowrocket-ADBlock-Rules-Forever/lazy_group.conf"
OUTPUT_FILE = "lazy_group_chain.conf"

# 根据本地实际节点调整这两项（添加 SOCKS-美国 后改成 "SOCKS-日本,SOCKS-美国"）
LANDING_NODES = "SOCKS-日本共享17"
EXCLUDE_REGEX = "SOCKS-"  # 排除所有以 SOCKS- 开头的落地节点，防循环依赖

def fetch_upstream(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")

def move_google_before_ai(rule_lines: list[str]) -> list[str]:
    ai_idx = -1
    google_idx = -1
    for idx, raw in enumerate(rule_lines):
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        low = s.lower()
        if ai_idx == -1 and low.startswith("rule-set,") and (
            "/ai/ai.list," in low or low.endswith(",ai")
        ):
            ai_idx = idx
        if google_idx == -1 and low.startswith("rule-set,") and (
            "/google/google.list," in low or low.endswith(",谷歌服务")
        ):
            google_idx = idx
    if ai_idx != -1 and google_idx != -1 and google_idx > ai_idx:
        google_line = rule_lines.pop(google_idx)
        rule_lines.insert(ai_idx, google_line)
    return rule_lines

def transform(text: str) -> str:
    # 校验上游内容完整，避免抓到错误页面覆盖旧配置
    for sec in ("[General]", "[Proxy Group]", "[Rule]"):
        if sec not in text:
            raise ValueError(f"上游配置缺少 {sec} 段，中止本次更新")

    lines = text.splitlines()
    out: list[str] = []
    rule_buffer: list[str] = []
    section = ""
    has_chain_missing = False

    def flush_general():
        nonlocal has_chain_missing
        if not has_chain_missing:
            out.append("close-if-proxy-chain-missing = true")
            has_chain_missing = True

    def flush_rules():
        nonlocal rule_buffer
        if rule_buffer:
            out.extend(move_google_before_ai(rule_buffer))
            rule_buffer = []

    for line in lines:
        stripped = line.strip()

        # 检测段落切换
        if stripped.startswith("[") and stripped.endswith("]"):
            if section == "[General]":
                flush_general()
            elif section == "[Rule]":
                flush_rules()

            section = stripped
            out.append(line)

            # 在 [Proxy Group] 最顶部插入链式组
            if section == "[Proxy Group]":
                out.append(
                    f"⛓️ 链式前置 = select,policy-regex-filter=^((?!({EXCLUDE_REGEX})).)*$"
                )
                out.append(f"🏠 链式出口 = select,{LANDING_NODES}")
            continue

        if section == "[General]":
            if re.match(r"^#?\s*close-if-proxy-chain-missing\s*=", stripped):
                out.append("close-if-proxy-chain-missing = true")
                has_chain_missing = True
            else:
                out.append(line)
            continue

        if section == "[Proxy Group]":
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                out.append(line)
                continue

            name, rhs = line.split("=", 1)
            rhs_s = rhs.strip()

            # 原有 select 分组：把「🏠 链式出口」插入第 2 位（避开带正则筛选的 select 组）
            if rhs_s.lower().startswith("select,") and "policy-regex-filter=" not in rhs_s:
                _, rest = rhs_s.split(",", 1)
                parts = [p.strip() for p in rest.split(",")]
                if "🏠 链式出口" not in parts:
                    parts.insert(1, "🏠 链式出口")
                out.append(f"{name.strip()} = select,{','.join(parts)}")
            # 区域测速组：排除 SOCKS- 落地节点，防止循环依赖
            elif "policy-regex-filter=" in rhs_s:
                prefix, filt = rhs_s.split("policy-regex-filter=", 1)
                split_filt = re.split(
                    r"(?=,(?:interval|timeout|tolerance|url|select|policy-select-name|use)=)",
                    filt,
                    maxsplit=1,
                )
                regex_part = split_filt[0].strip()
                tail = split_filt[1] if len(split_filt) > 1 else ""
                if regex_part and EXCLUDE_REGEX not in regex_part and not regex_part.startswith("(?=.*("):
                    regex_part = f"(?=.*({regex_part}))^((?!({EXCLUDE_REGEX})).)*$"
                out.append(f"{name.strip()} = {prefix}policy-regex-filter={regex_part}{tail}")
            else:
                out.append(line)
            continue

        if section == "[Rule]":
            rule_buffer.append(line)
            continue

        out.append(line)

    if section == "[General]":
        flush_general()
    elif section == "[Rule]":
        flush_rules()

    return "\n".join(out) + "\n"

if __name__ == "__main__":
    raw = fetch_upstream(UPSTREAM_URL)
    result = transform(raw)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write(result)
