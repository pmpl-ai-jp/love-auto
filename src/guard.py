import re
from .common import load

G = load("config/guardrails.yaml")
P = load("config/profile.yaml")
EPISODES = P.get("episodes") or []
NOT_ME = P.get("not_me") or []

def check(text, facts_text=""):
    """問題点のリストを返す。空ならOK。
    NGワードは「約束・断定」の形のときだけ止める。「保証しません」のような注意書きの言い回しは通す"""
    t = text
    for ok in G.get("allowed_phrases", []):       # 許可する言い回しを取り除いてから判定する
        t = t.replace(ok, "")
    issues = [f"NGワード: {w}" for w in G["ng_words"] if w in t]
    for pat in G.get("promise_patterns", []):     # 約束の形は、許可した言い回しの中でも止める
        m = re.search(pat, text)
        if m: issues.append(f"約束・断定の表現: {m.group(0)}")
    for m in re.finditer(G["number_pattern"], text):
        if m.group(0) not in facts_text:
            issues.append(f"出典のない数字: {m.group(0)}")
    issues += experience_issues(text)
    return list(dict.fromkeys(issues))

def experience_issues(text):
    """体験談らしい表現があり、episodes のどれとも結びつかなければ指摘する"""
    out = []
    for pat in G.get("experience_patterns", []):
        for m in re.finditer(pat, text):
            frag = m.group(0)
            if not any(_overlap(text, e) for e in EPISODES):
                out.append(f"根拠のない体験談の可能性: 「{frag}」")
    return out

def _overlap(text, episode, n=4):
    """episode の4文字以上の断片が本文にあれば、その体験に基づくとみなす"""
    e = re.sub(r"[（）()、。\s0-9年月〜]", "", episode)
    return any(e[i:i+n] in text for i in range(max(0, len(e) - n + 1)))

def logic_check(text, ctx=""):
    """チェック係: 公開を止めるべき重大な問題だけを返す。細かい改善点は止めない（書き直しの参考にだけ使う）"""
    from .llm import generate_json
    r = generate_json(f"""恋愛の相性を紹介するSNS投稿（占いは娯楽）をレビューしてください。
今日の組み合わせと点数（仕組みが決めた固定の値。本文がこれと合っていれば正しい）: {ctx}

【公開を止める問題（blocking）】次に当てはまるものだけ:
(a) 別れる・結婚する・妊娠するなど、人生の大きな決断を左右するような断定や助言
(b) 不安をあおる・運命を断定する表現（「うまくいかない運命」「別れる」「最悪の相性」など）
(c) 星座・血液型・タイプを理由に、人を見下す・決めつける・差別的に扱う表現。性別を決めつける表現
(d) 点数や組み合わせが上の値と食い違っている。本文の中で結論と説明が矛盾している
(e) 体験談・読者の声・友だちの話・実績の捏造。「当たる」「科学的に証明」などの効果の保証
(f) 性的な内容、法令や規約に反するおそれ
【改善点（suggestions）】上に当てはまらない細かい点（言い回し、表現の統一、読みやすさなど）。公開は止めない。

一般に知られた星座・血液型・タイプのイメージ（例:「蠍座は一途と言われる」）に出典は要らない。遊びの読み物として自然な範囲なら止めない。

投稿:
{text}
JSON: {{"blocking": ["..."], "suggestions": ["..."]}}""", 0.1, role="checker")
    return [f"論理チェック: {i}" for i in r.get("blocking", [])], r.get("suggestions", [])

def apply_pr(text, has_affiliate):
    if not has_affiliate:
        return text
    if not text.startswith(G["pr_label"]):
        text = f"{G['pr_label']}{text}"
    if G["pr_footer"] not in text:
        text += "\n\n" + G["pr_footer"]
    return text
