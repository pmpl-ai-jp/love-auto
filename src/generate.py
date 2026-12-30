"""毎朝実行: 今日の相性の組み合わせを決める（pairs.py）→ 執筆係 → チェック係 の順に動き、当日分を queue/ に保存"""
import random, json, os, re
from .common import load, now, save_post, killed, ROOT, in_warmup, setting, scrub
from .llm import generate_json
from .guard import check, logic_check, G
from .budget import BudgetExceeded
from . import pairs

S = load("config/settings.yaml")
FACTS = load("data/facts.yaml")["facts"] or []
FACTS_TEXT = "\n".join(f["text"].format(**f.get("value", {})) for f in FACTS)

# ---------------- 似すぎの防止 ----------------
def _grams(t, n=3):
    t = re.sub(r"[\s・、。！？!?「」『』（）()\n]", "", t or "")
    return {t[i:i + n] for i in range(len(t) - n + 1)}

def similarity(a, b):
    """2つの文章の言葉の重なり（0〜1）。文字3つ組の共通部分で測る"""
    A, B = _grams(a), _grams(b)
    return len(A & B) / max(1, min(len(A), len(B)))

def _recent_posts(n):
    from .common import iter_posts
    xs = [p for _, p in iter_posts() if p.get("status") in ("approved", "published")]
    return sorted(xs, key=lambda p: p["created"])[-n:]

def recent_texts(n=20): return [p.get("text", "") for p in _recent_posts(n)]

def recent_openings(n=20):
    """直近の投稿の1行目（書く役に「同じ言い回しは避ける」と伝えるため）"""
    return [t.strip().splitlines()[0][:60] for t in recent_texts(n) if t.strip()]

def recent_scenes(n=3): return [p.get("scene") for p in _recent_posts(n) if p.get("scene")]

def too_similar(text):
    """過去の投稿とほぼ同じ文章になっていないか。組み合わせが違えば似た骨組みになるので、基準は高め"""
    from .common import iter_posts
    today = f"{now():%Y%m%d}"
    for _, p in iter_posts():
        if p.get("status") not in ("approved", "published"): continue
        old = p.get("text", ""); th = 0.6 if p["id"].startswith(today) else 0.7
        v = similarity(text, old)
        if v >= th:
            return [f"過去の投稿「{old.strip().splitlines()[0][:25]}」とほぼ同じ文章になっている（重なり{v:.2f}）。場面・言い回しを変えて書き直す"]
    return []

# ---------------- 文体 ----------------
def style_rules():
    st = load("config/style.yaml") if (ROOT / "config/style.yaml").exists() else {}
    rules = "\n- 次の言い回しは使わない: " + "、".join(G.get("ai_phrases", []))
    rules += "\n- 「〜と思います」「〜と考えます」は1投稿に2回まで"
    rules += "\n- 同じ語尾を3文続けない"
    if st.get("notes"): rules += "\n- 文体の特徴（これに寄せる）: " + "／".join(st["notes"])
    if st.get("phrases"): rules += "\n- よく使う言い回し（自然に使える場面なら使う）: " + "、".join(st["phrases"])
    if st.get("avoid"): rules += "\n- 使わない言い回し: " + "、".join(st["avoid"])
    return rules

def ai_tone_issues(text):
    """AIっぽい決まり文句や、ぼかし表現の多用を見つける（書き直しの参考にするだけで、公開は止めない）"""
    out = [f"AIっぽい言い回し「{p}」" for p in G.get("ai_phrases", []) if p.replace("〜", "") in text]
    n = sum(text.count(h) for h in G.get("hedge_words", []))
    if n > G.get("hedge_max", 2): out.append(f"「〜と思います」「〜と考えます」が{n}回ある。2回までにする")
    return out

# ---------------- 書く指示 ----------------
BASE = """あなたは、恋愛の相性を楽しく読み解くSNSアカウントの中の人です。人物像: {persona}
想定読者: {reader}
今日の組み合わせ: {a} × {b}（{kind_name}）
相性の点数: {score}点（{band}）。この点数は仕組みが決めた固定の値なので、変えない。本文に「{score}点」の形で1回だけ書く
場面: {scene}（この場面に合わせて書く）
{a}の特徴（材料。これ以外の性格づけを足さない）: {traits_a}
{b}の特徴（同上）: {traits_b}
{note}ルール:
- 恋愛の相性だけを書く（友だち・仕事の相性は書かない）
- 相手は「お相手」「気になる人」「パートナー」と書く。「彼」「彼女」「男性」「女性」など、性別を決めつける言葉は使わない
- 「{a}」「{b}」は、ここに書いた表記のまま本文に入れる
- 1行目は必ず「{a}×{b}、相性は{score}点」にする（末尾に絵文字を添えてよい）。場面や共感の一言から始めない。場面は2行目以降で触れる
- 「かも」は使わない。特徴や傾向は「〜しがち」「〜しやすい」「〜なところがある」で言い切る
- 点数が低めでも、不安をあおらない。「ここに気をつけると仲良くなれる」の形で前向きに終える。「別れる」「うまくいかない」と言い切らない
- 人を決めつけたり見下したりしない（「〜はダメ」と書かない）
- 別れる・結婚する・妊娠するなど、人生の大きな決断には触れない。性的な内容は書かない
- 占いは娯楽。「当たる」「的中」「科学的に」「証明」とは書かない
- 体験談・読者の声・友だちの話・実績を作らない。筆者の経験も書かない
- 数字は、指定の点数だけ。ほかの点数や「100点満点」「満点」は書かない
- 「MBTI」とは書かず、「16タイプ診断」「タイプ」と書く
{kind_rule}"""

KIND_RULES = {
    "zodiac": "- 星座の特徴は、上の材料と、一般によく言われるイメージの範囲で書く",
    "blood": "- 血液型は「よく言われるイメージ」として、遊びの読み物として書く。血液型で性格が決まる、とは書かない",
    "mbti": "- タイプの特徴は、上の材料だけを使う。タイプ名（INFPなど）は、ここに書いた表記のまま使う",
}

# q: 最後を問いかけで終える型か。問いかけなしの型は、1日に1本まで
TYPES = {
    "score": {"q": True, "text": "点数から入る型で書く。1行目は「{a}×{b}、相性は{score}点」。続けて、うまくいく点を2文、気をつけたい点を1文、場面に寄せた具体的な様子を1文。最後は、読者が返信しやすい問いかけの一文で締める。"},
    "scene": {"q": True, "text": "場面は2行目から書く型で書く。1行目は「{a}×{b}、相性は{score}点」。2行目に、指定された場面の短い一言（例:「ケンカしたあと、先に連絡するのはどっち？」の形）。続けて、{a}×{b}だとどうなりやすいかを2文、仲良くなるコツを2文。点数は1行目だけに書く。最後は、読者が返信しやすい問いかけの一文で締める。"},
    "views": {"q": True, "text": "2つの視点型で書く。1行目は「{a}×{b}、相性は{score}点」。続けて、「{a}の人は〜」「{b}の人は〜」を1文ずつ並べ、すれ違いやすい点を1文、その橋渡しのコツを1文、ふたりで楽しめることを1文。最後は、読者が返信しやすい問いかけの一文で締める。"},
    "tips": {"q": True, "text": "コツ型で書く。1行目は「{a}×{b}、相性は{score}点」。続けて、「・」で始まる行にコツを3つ。点数は1行目だけに書く。最後は、読者が返信しやすい問いかけの一文で締める。"},
    "oneliner": {"q": False, "text": "一言型で書く。1行目は「{a}×{b}、相性は{score}点」。続けて、この組み合わせの魅力、すれ違いやすい点、うまくいくコツを、1文ずつ、3〜4文で言い切る。箇条書きは使わない。最後に問いかけは付けない。最後の一文は、前向きに言い切る文にする。"},
    "story": {"q": True, "text": "小話型で書く。1行目は「{a}×{b}、相性は{score}点」。続けて、指定された場面を3〜4文で描く（{a}の人と{b}の人が出てくる）。点数は1行目だけに書く。最後の前の1文で、仲良くなるコツを添える。箇条書きは使わない。最後は、読者が返信しやすい問いかけの一文で締める。"},
}

TAIL = "170〜260字。行数は10行まで。やさしい話し言葉で、会話するような口調。箇条書きは「・」で項目だけを並べる。括弧書きの補足は書かない。読者への呼びかけを入れる場合は「あなた」にそろえ、「みなさん」「皆さん」は使わない。最後の問いかけの文は絵文字を付けず「？」で終える。URL、ハッシュタグ、他媒体への案内は書かない。JSON: {\"text\": \"...\"}"

def type_asks(fmt): return TYPES.get(fmt, {}).get("q", True)

def recent_formats(n):
    return [p["format"] for p in _recent_posts(n * 2) if p.get("format")][-n:]

def pick_formats(n):
    """n本分の型をランダムに選ぶ。同じ日に同じ型を使わない・直近の投稿と被らない・問いかけなしの型は1日1本まで"""
    for m in (6, 3, 0):                      # 直近m本と被らない形で選べなければ、条件をゆるめる
        recent = set(recent_formats(m))
        for _ in range(200):
            sel = []
            for _i in range(n):
                c = [k for k in TYPES if k not in recent and k not in sel]
                if not c: break
                sel.append(random.choice(c))
            if len(sel) == n and sum(1 for k in sel if not TYPES[k]["q"]) <= 1: return sel
    return ["score"] * n

def build_prompt(inf, scene, fmt):
    t = TYPES[fmt]
    p = BASE.format(persona=S["persona"], reader=S["reader"], kind_name=inf["kind_name"], a=inf["a"], b=inf["b"],
                    score=inf["score"], band=inf["band"], scene=scene, traits_a=inf["traits_a"], traits_b=inf["traits_b"],
                    note=(f"星座の元素から見ると: {inf['note']}\n" if inf["note"] else ""),
                    kind_rule=KIND_RULES[inf["kind"]]) + style_rules()
    op = recent_openings(20)
    if op: p += "\n最近の投稿の1行目（これと同じ言い回しは使わない。別の言い方で書く）:\n- " + "\n- ".join(op)
    tail = TAIL
    if not t["q"]:
        tail = tail.replace("最後の問いかけの文は絵文字を付けず「？」で終える。", "文末は言い切りで終え、「？」で終えない。")
    return p + "\nThreads用の投稿を1つ。" + t["text"].format(a=inf["a"], b=inf["b"], score=inf["score"]) + tail

# ---------------- チェック ----------------
GENDER_WORDS = ["彼", "男性", "女性", "男子", "女子", "旦那", "嫁"]

def compat_issues(text, inf):
    """点数・組み合わせが指定どおりか、性別を決めつける言葉がないか（AIを使わない機械チェック）"""
    out = []
    if f"{inf['score']}点" not in text:
        out.append(f"指定の点数「{inf['score']}点」が本文にない")
    others = {m for m in re.findall(r"([0-9０-９]{1,3})\s*点", text)} - {str(inf["score"])}
    if others:
        out.append(f"指定以外の点数が入っている: {sorted(others)}。点数は{inf['score']}点だけ")
    for x in (inf["a"], inf["b"]):
        if x not in text: out.append(f"組み合わせの表記「{x}」が本文にない（そのまま入れる）")
    first = text.strip().splitlines()[0] if text.strip() else ""
    opening = f"{inf['a']}×{inf['b']}"
    if opening not in first or f"{inf['score']}点" not in first or first.index(opening) > 3:
        out.append(f"1行目は「{opening}、相性は{inf['score']}点」にする（場面や共感の一言から始めない）")
    for w in GENDER_WORDS:
        if w in text: out.append(f"性別を決めつける言葉「{w}」が入っている。「お相手」「気になる人」などにする"); break
    return out

def threads_format_issues(text, ask=True):
    """Threadsの文章の形の崩れを見つける（箇条書きの途中の説明・括弧書きの補足・最後の問いかけ・呼びかけの不統一）"""
    out = []
    lines = text.split("\n")
    bullets = [i for i, l in enumerate(lines) if l.strip().startswith("・")]
    if bullets:
        for i in range(bullets[0], bullets[-1] + 1):
            s = lines[i].strip()
            if s and not s.startswith("・"):
                out.append(f"箇条書きの途中に説明が入っている:「{s[:20]}」。説明は箇条書きのあとにまとめる"); break
    if re.search(r"[（(][^）)]{3,}[）)]", text):
        out.append("括弧書きの補足が入っている。補足は本文の文にする")
    tail = text.strip().splitlines()[-1].strip() if text.strip() else ""
    if ask and not re.search(r"[？?][」』）)]?\s*$", tail):
        out.append("最後の一文が問いかけ（「？」で終わる質問）になっていない。読者が返信しやすい短い質問で締める")
    if not ask and re.search(r"[？?][」』）)]?\s*$", tail):
        out.append("この型は問いかけで終えない。最後の一文は、「？」を使わず、言い切って終える")
    if re.search(r"みなさん|皆さん|皆様", text):
        out.append("呼びかけが「あなた」にそろっていない（「みなさん」を使っている）")
    return out

def style_issues(text):
    """文体の軽い指摘。1回だけ書き直させ、それでも残ったら、そのまま投稿する"""
    out = []
    lines = text.split("\n")
    if re.search(r"(私|僕)[はが].{0,25}(て|んで)きました", text):
        out.append("「私は〜してきました」の経験アピールが入っている。経験の話は書かない")
    if re.search(r"私の見方|個人的には|私は.{0,12}(考え|思)(て|い)", text):
        out.append("「私の見方では」のような予防線が入っている。言い切る（「〜しがち」「〜しやすい」の形でよい）")
    if re.search(r"(ていません|ではありません|できません|分かりません)", text):
        out.append("説明口調の敬語（「〜ていません」など）が入っている。話し言葉にする")
    if any(re.search(r"(たいです|と考えています|と思っています)。?$", l.strip()) for l in lines):
        out.append("「〜したいです」のような願望で終わる文がある。言い切る")
    return out

# ---------------- 今日の相性ランキング（朝の1本） ----------------
DAILY_TAIL = "全体で250〜400字。行数は20行まで。やさしい話し言葉で、会話するような口調。括弧書きの補足は書かない。呼びかけは「あなた」にそろえ、「みなさん」「皆さん」は使わない。最後の問いかけの文は絵文字を付けず「？」で終える。URL、ハッシュタグ、他媒体への案内は書かない。JSON: {\"text\": \"...\"}"

def current_main_kind():
    """本編が今どの種類の期間か。今日の本編が作られていればその種類、まだなら次に出す組み合わせの種類"""
    for p in sorted((ROOT / "queue").glob(f"{now():%Y%m%d}-threads-*.json")):
        try:
            stage = json.loads(p.read_text(encoding="utf-8")).get("stage")
        except Exception:
            continue
        if stage in pairs.KIND_NAME: return stage
    items = pairs.peek(1)
    return items[0]["kind"] if items else "zodiac"

def daily_feature():
    """今日の主役と、相性の良い順の相手全員（ランキング）。16タイプの期間中は16タイプ、それ以外（星座・血液型の期間中）は星座で出す。
    主役は立ち上げ日からの日数で順に回し、相手は pairs の固定の点数表から全員を点数順に並べる"""
    from .common import launch_date
    kind = "mbti" if current_main_kind() == "mbti" else "zodiac"
    names = pairs.names(kind)
    idx = (now().date() - launch_date()).days % len(names)
    star = names[idx]
    next_star = names[(idx + 1) % len(names)]
    scored = sorted(((pairs.score(kind, star, b), j, b) for j, b in enumerate(names) if b != star), key=lambda x: (-x[0], x[1]))
    return kind, star, scored, next_star

def build_daily_prompt(kind, star, top, next_star):
    disp = lambda x: pairs.display_name(kind, x)
    star_label = "主役のタイプ" if kind == "mbti" else "主役の星座"
    ask_word = "あなたのタイプは何位だった？" if kind == "mbti" else "あなたの星座は何位だった？"
    kind_rule = "\n- 「MBTI」とは書かず、「16タイプ診断」「タイプ」と書く。タイプ名は、ここに書いた表記のまま使う" if kind == "mbti" else ""
    lines = "\n".join(f"{i}位 {disp(b)} {sc}点" for i, (sc, _j, b) in enumerate(top, 1))
    p = f"""あなたは、恋愛の相性を楽しく読み解くSNSアカウントの中の人です。人物像: {S["persona"]}
想定読者: {S["reader"]}
今日の相性ランキングを書く。{star_label}は「{disp(star)}」で固定。相手は全員で、相性の点数が高い順に次のとおり（点数は仕組みが決めた固定の値なので、変えない。順位も変えない）:
{lines}
形:
- 1行目は「今日の相性ランキング」に絵文字を添えてよい
- 2行目は「主役は{disp(star)}」に絵文字を添えてよい
- 空行のあと、順位を1行ずつ全部書く（上の形のまま。相手の表記と点数と順位を変えない。1位の行の後ろにだけ、今日やると良いことを15字ほどで一言添えてよい）
- 空行のあと、「明日は{disp(next_star)}が主役です」の形で、明日の主役を予告する一文を書く
- 最後は「{ask_word}」の形で、読者が返信しやすい問いかけの一文で締める
ルール:
- 恋愛の相性だけを書く（友だち・仕事の相性は書かない）
- 「かも」は使わない。一言コメントは「〜のがおすすめ」「〜に良い日」の形で言い切る
- 人を決めつけたり見下したりしない。別れる・結婚するなど、人生の大きな決断には触れない。性的な内容は書かない
- 占いは娯楽。「当たる」「的中」「科学的に」「証明」とは書かない
- 体験談・読者の声・実績を作らない。数字は、指定の点数だけ
- 「彼」「彼女」「男性」「女性」など、性別を決めつける言葉は使わない{kind_rule}""" + style_rules()
    return p + "\nThreads用の投稿を1つ。" + DAILY_TAIL

def daily_issues(kind, text, star, top):
    """主役・相手・点数が指定どおりか、性別を決めつける言葉がないか（機械チェック）"""
    out = []
    disp = lambda x: pairs.display_name(kind, x)
    if disp(star) not in text: out.append(f"主役の表記「{disp(star)}」が本文にない（そのまま入れる）")
    if "明日" not in text: out.append("明日の主役の予告（「明日は〜が主役です」）が本文にない")
    for sc, _j, b in top:
        if disp(b) not in text: out.append(f"相手の表記「{disp(b)}」が本文にない（そのまま入れる）")
    got = sorted(int(m) for m in re.findall(r"([0-9０-９]{1,3})\s*点", text.replace("０", "0").replace("１", "1").replace("２", "2").replace("３", "3").replace("４", "4").replace("５", "5").replace("６", "6").replace("７", "7").replace("８", "8").replace("９", "9")))
    want = sorted(sc for sc, _j, _b in top)
    if got != want: out.append(f"点数は指定の全部（{want}）だけを、それぞれ1回ずつ書く。今は {got}")
    for w in GENDER_WORDS:
        if w in text: out.append(f"性別を決めつける言葉「{w}」が入っている"); break
    return out

def make_daily():
    kind, star, top, next_star = daily_feature()
    prompt = build_daily_prompt(kind, star, top, next_star)
    issues = ["未生成"]; soft = []; out = {"text": ""}
    tries = G["max_rewrite"] + 2
    ctx = f"今日の相性ランキング（{pairs.KIND_NAME[kind]}）。主役は{star}、相手は全員"
    for attempt in range(tries):
        soft = []
        out = generate_json(prompt, role="writer"); text = out["text"]
        issues = check(text, FACTS_TEXT)
        if not issues: issues = daily_issues(kind, text, star, top)
        if not issues: issues = threads_format_issues(text, ask=True)
        suggestions = []
        if not issues: issues, suggestions = logic_check(text, ctx)
        if not issues: suggestions = list(suggestions) + ai_tone_issues(text)
        if not issues:
            soft = style_issues(text)
            if soft and attempt < tries - 1:
                prompt += f"\n文体のルールに合わない点があります。内容は保ったまま、次の点だけ直してください: {soft}"
                continue
            break
        prompt += f"\n前回の出力に問題がありました。修正してください: {issues}"
    post = {"id": f"{now():%Y%m%d}-best-0", "kind": "threads", "stage": "daily", "idea": f"今日の相性ランキング（主役は{star}）",
            "created": now().isoformat(), "issues": issues, "format": "ranking", "scene": None,
            "pairs": [{"kind": kind, "a": star, "b": b, "score": sc} for sc, _j, b in top],
            "text": out.get("text", ""), "topic": (S.get("threads_topics") or {}).get(kind, "")}
    if soft: post["style_notes"] = soft
    post["status"] = "rejected" if issues else "approved"
    save_post(post); print(post["id"], post["status"], post["issues"])
    return post

# ---------------- 1本つくる ----------------
def make(idx, item, fmt):
    inf = pairs.info(item); scene = pairs.pick_scene(item, recent_scenes(3))
    prompt = build_prompt(inf, scene, fmt)
    issues = ["未生成"]; soft = []; out = {"text": ""}
    tries = G["max_rewrite"] + 2
    ctx = f"{inf['a']}×{inf['b']}（{inf['kind_name']}）、{inf['score']}点、場面: {scene}"
    for attempt in range(tries):
        soft = []
        out = generate_json(prompt, role="writer"); text = out["text"]
        issues = check(text, FACTS_TEXT)
        if not issues: issues = compat_issues(text, inf)
        if not issues: issues = threads_format_issues(text, ask=type_asks(fmt))
        if not issues: issues = too_similar(text)
        suggestions = []
        if not issues: issues, suggestions = logic_check(text, ctx)
        if not issues: suggestions = list(suggestions) + ai_tone_issues(text)
        if not issues:
            soft = style_issues(text)
            if soft and attempt < tries - 1:
                prompt += f"\n文体のルールに合わない点があります。内容は保ったまま、次の点だけ直してください: {soft}"
                continue
            break
        prompt += f"\n前回の出力に問題がありました。修正してください: {issues}"
    post = {"id": f"{now():%Y%m%d}-threads-{idx}", "kind": "threads", "stage": item["kind"], "idea": f"{inf['a']}×{inf['b']}（{scene}）",
            "created": now().isoformat(), "issues": issues, "format": fmt, "scene": scene, "love_score": inf["score"],
            "pair": {k: item[k] for k in ("id", "kind", "a", "b", "round", "cycle")},
            "text": out.get("text", ""), "topic": (S.get("threads_topics") or {}).get(item["kind"], "")}
    if soft: post["style_notes"] = soft
    post["status"] = "rejected" if issues else "approved"      # 全自動: 問題が残った投稿は出さずに捨てる
    save_post(post); print(post["id"], post["status"], post["issues"])
    return post

def main():
    if killed(): print("KILL_SWITCH ON: skip"); return
    n = setting("threads_per_day")
    q = ROOT / "queue"; q.mkdir(exist_ok=True)
    # 今日分でまだ無い番号だけ作る（遅れて動いた定時実行が、公開済みの投稿を上書きしないように）
    todo = [i for i in range(n) if not (q / f"{now():%Y%m%d}-threads-{i}.json").exists()]
    if not (q / f"{now():%Y%m%d}-best-0.json").exists():
        try: make_daily()                            # 朝の「今日の相性ランキング」。本編とは別に1本
        except BudgetExceeded as e: print(e)
    if not todo: print(f"今日分はすでに{n}本あるため、作り直さない"); return
    print("立ち上げ期間中" if in_warmup() else "通常運用")
    approved, rejected = [], []
    try:
        cands = pairs.peek(len(todo) * 2 + 2); used = 0
        fm = pick_formats(len(todo))
        for k, i in enumerate(todo):
            for attempt in range(2):                 # 止まったら、次の組み合わせで1回だけ作り直す
                if used >= len(cands): break
                it = cands[used]; used += 1
                p = make(i, it, fm[k])
                if p["status"] == "approved": approved.append(it); break
                rejected.append(it)
    except BudgetExceeded as e:
        print(e)
    finally:
        pairs.finish(approved, rejected)             # 進み具合を保存（公開できた組み合わせだけ進める）

if __name__ == "__main__":
    main()
