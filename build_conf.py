import re
import urllib.request

UPSTREAM_URL = "https://johnshall.github.io/Shadowrocket-ADBlock-Rules-Forever/lazy_group.conf"
OUTPUT_FILE = "lazy_group_chain.conf"

# 本地落地节点统一前缀（半角短横线；用于 🏠 链式出口 抓取，并从前置组与区域测速组中排除）
# 若以后新增多种前缀，可用 | 分隔，例如 "静态-|落地-"
EXCLUDE_REGEX = "静态-"

# 将默认选项为 PROXY 的 select 策略组改为默认选择 🏠 链式出口
DEFAULT_PROXY_TO_CHAIN = True

# 可选：在 ⛓️ 链式前置 和区域测速组中顺便排除机场提示节点（需要时取消下一行注释）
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

    landing_regex = EXCLUDE_REGEX.strip()
    if not landing_regex:
        raise ValueError("EXCLUDE_REGEX 不能为空")

    excl = "|".join(part for part in (landing_regex, EXTRA_EXCLUDE_REGEX.strip()) if part)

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

            # 在 [Proxy Group] 最顶部插入链式前置与链式出口
            if section == "[Proxy Group]":
                out.append(f"⛓️ 链式前置 = select,policy-regex-filter=^((?!({excl})).)*$")
                out.append(f"🏠 链式出口 = select,policy-regex-filter={landing_regex}")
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

            # 原有 select 业务组：将 🏠 链式出口 插入第 2 位，并将默认 PROXY 改为默认 🏠 链式出口
            if rhs_s.lower().startswith("select,") and "policy-regex-filter=" not in rhs_s:
                _, rest = rhs_s.split(",", 1)
                parts = [p.strip() for p in rest.split(",")]
                orig_policies = [p for p in parts if p and "=" not in p]
                if "🏠 链式出口" not in parts:
                    parts.insert(1, "🏠 链式出口")

                if DEFAULT_PROXY_TO_CHAIN:
                    has_select_name = False
                    for idx, part in enumerate(parts):
                        m = re.match(r"^policy-select-name\s*=\s*(.+)$", part, re.IGNORECASE)
                        if m:
                            has_select_name = True
                            if m.group(1).strip().lower() == "proxy":
                                parts[idx] = "policy-select-name=🏠 链式出口"

                    # 兼容上游后续若移除 policy-select-name、仅用 select=索引 或首位策略为 PROXY 的情况
                    if not has_select_name:
                        select_idx_match = next(
                            (
                                re.match(r"^select\s*=\s*(\d+)$", p, re.IGNORECASE)
                                for p in parts
                                if re.match(r"^select\s*=\s*\d+$", p, re.IGNORECASE)
                            ),
                            None,
                        )
                        target_idx = int(select_idx_match.group(1)) if select_idx_match else 0
                        if (
                            0 <= target_idx < len(orig_policies)
                            and orig_policies[target_idx].lower() == "proxy"
                        ):
                            if select_idx_match:
                                parts = [
                                    p
                                    for p in parts
                                    if not re.match(r"^select\s*=\s*\d+$", p, re.IGNORECASE)
                                ]
                            parts.append("policy-select-name=🏠 链式出口")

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
                already_excluded = landing_regex in regex_part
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
