import re
import urllib.request

UPSTREAM_URL = "https://johnshall.github.io/Shadowrocket-ADBlock-Rules-Forever/lazy_group.conf"
OUTPUT_FILE = "lazy_group_chain.conf"

# 1. 本地节点分组名称（须与 Shadowrocket 首页分组名一致，避免与“🏠 链式出口”同名）
LOCAL_EXIT_GROUP = "本地节点"
# True = 带 use=true 展开组内全部节点；若导入后 🏠 链式出口 为空，改为 False 再试
EXPAND_LOCAL_GROUP = True

# 2. 本地落地节点统一前缀（用 | 分隔，用于从 ⛓️ 链式前置 和区域测速组中排除）
# 注意：使用“静态-”（含连字符），一般不会误伤名字里仅含“静态IP/静态住宅”的普通机场节点
EXCLUDE_REGEX = "静态-"

# 可选：顺便过滤常见机场提示节点（如需要，取消下面这行的注释）
# EXTRA_EXCLUDE_REGEX = "剩余流量|到期|官网|套餐|重置|过期"
EXTRA_EXCLUDE_REGEX = ""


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
    for sec in ("[General]", "[Proxy Group]", "[Rule]"):
        if sec not in text:
            raise ValueError(f"上游配置缺少 {sec} 段，中止本次更新")

    excl = "|".join(part for part in (EXCLUDE_REGEX.strip(), EXTRA_EXCLUDE_REGEX.strip()) if part)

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

        if stripped.startswith("[") and stripped.endswith("]"):
            if section == "[General]":
                flush_general()
            elif section == "[Rule]":
                flush_rules()

            section = stripped
            out.append(line)

            if section == "[Proxy Group]":
                if excl:
                    out.append(f"⛓️ 链式前置 = select,policy-regex-filter=^((?!({excl})).)*$")
                else:
                    out.append("⛓️ 链式前置 = select,policy-regex-filter=.*")

                exit_line = f"🏠 链式出口 = select,{LOCAL_EXIT_GROUP}"
                if EXPAND_LOCAL_GROUP:
                    exit_line += ",use=true"
                out.append(exit_line)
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

            # 原有 select 业务组：把 🏠 链式出口 插入第 2 位（跳过自带正则的 select 组）
            if rhs_s.lower().startswith("select,") and "policy-regex-filter=" not in rhs_s:
                _, rest = rhs_s.split(",", 1)
                parts = [p.strip() for p in rest.split(",")]
                if "🏠 链式出口" not in parts:
                    parts.insert(1, "🏠 链式出口")
                out.append(f"{name.strip()} = select,{','.join(parts)}")
            # 所有带正则筛选的分组：统一排除落地节点（及可选的提示节点）
            elif "policy-regex-filter=" in rhs_s and excl:
                prefix, filt = rhs_s.split("policy-regex-filter=", 1)
                split_filt = re.split(
                    r"(?=,(?:interval|timeout|tolerance|url|select|policy-select-name|use)=)",
                    filt,
                    maxsplit=1,
                )
                regex_part = split_filt[0].strip()
                tail = split_filt[1] if len(split_filt) > 1 else ""
                already_excluded = bool(EXCLUDE_REGEX) and EXCLUDE_REGEX in regex_part
                if regex_part and not already_excluded and not regex_part.startswith("(?=.*("):
                    regex_part = f"(?=.*({regex_part}))^((?!({excl})).)*$"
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
