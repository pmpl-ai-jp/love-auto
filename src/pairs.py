"""相性の組み合わせを決める係（AIは使わない）。
星座・血液型・16タイプを、種類ごとに出し切るまで連続して出す。
点数は組み合わせごとに固定（同じ組み合わせは、いつ出しても同じ点数）。"""
import json, random, hashlib, itertools
from .common import ROOT, load

STATE = "data/love_state.json"
SALT = "love-v1"          # 点数の計算の種。変えると、すべての点数が変わる（途中で変えない）

# 星座: 並び順は一般的な順。（元素, 特徴の材料）
SIGNS = {
    "牡羊座": ("火", "情熱的で行動が早い・まっすぐ・待つのが苦手"),
    "牡牛座": ("地", "マイペース・安定を好む・誠実"),
    "双子座": ("風", "好奇心が強い・おしゃべり・気持ちの切り替えが早い"),
    "蟹座": ("水", "面倒見がよい・感受性が豊か・身近な人を大事にする"),
    "獅子座": ("火", "堂々としている・愛情表現が大きい・認められたい"),
    "乙女座": ("地", "気配りが細やか・几帳面・慎重"),
    "天秤座": ("風", "バランス感覚がある・社交的・決めるのに迷いやすい"),
    "蠍座": ("水", "一途・思いが深い・簡単には本音を見せない"),
    "射手座": ("火", "自由・前向き・束縛が苦手"),
    "山羊座": ("地", "責任感が強い・堅実・コツコツ努力する"),
    "水瓶座": ("風", "独特の発想・友だちのような距離感・自分らしさを大事にする"),
    "魚座": ("水", "優しい・ロマンチック・相手の気持ちに寄りそう"),
}
# 血液型（よく言われるイメージ。性格が決まるという意味ではない）
BLOODS = {
    "A型": "慎重・気配り上手・まじめ",
    "B型": "マイペース・好奇心が強い・自分の世界を大事にする",
    "O型": "おおらか・面倒見がよい・決めたらまっすぐ",
    "AB型": "冷静・合理的・人との距離感が独特",
}
# 16タイプ: 4つの文字ごとの特徴を組み合わせて、材料にする
LETTERS = {
    "E": "人と話して元気が出る", "I": "ひとりの時間で充電する",
    "S": "目の前の事実や体験を大事にする", "N": "先の可能性や意味を考える",
    "T": "筋道や納得感で決める", "F": "気持ちや相手の思いを大事にする",
    "J": "予定を決めて進めたい", "P": "流れに合わせて柔軟に動きたい",
}
TYPES16 = ["INTJ", "INTP", "ENTJ", "ENTP", "INFJ", "INFP", "ENFJ", "ENFP",
           "ISTJ", "ISFJ", "ESTJ", "ESFJ", "ISTP", "ISFP", "ESTP", "ESFP"]

KIND_NAME = {"zodiac": "星座", "blood": "血液型", "mbti": "16タイプ診断"}

# 表示用の記号（本文では、名前の前に付けて使う。管理用の名前は変えない）
ZODIAC_SYMBOLS = {"牡羊座": "♈", "牡牛座": "♉", "双子座": "♊", "蟹座": "♋", "獅子座": "♌", "乙女座": "♍",
                  "天秤座": "♎", "蠍座": "♏", "射手座": "♐", "山羊座": "♑", "水瓶座": "♒", "魚座": "♓"}
BLOOD_SYMBOLS = {"A型": "🅰️", "B型": "🅱️", "O型": "🅾️", "AB型": "🆎"}
# 16タイプの色分け（NT=紫、NF=緑、SJ=青、SP=黄）
TYPE16_COLORS = {
    "INTJ": "🟣", "INTP": "🟣", "ENTJ": "🟣", "ENTP": "🟣",
    "INFJ": "🟢", "INFP": "🟢", "ENFJ": "🟢", "ENFP": "🟢",
    "ISTJ": "🔵", "ISFJ": "🔵", "ESTJ": "🔵", "ESFJ": "🔵",
    "ISTP": "🟡", "ISFP": "🟡", "ESTP": "🟡", "ESFP": "🟡",
}
DISPLAY_SYMBOLS = {"zodiac": ZODIAC_SYMBOLS, "blood": BLOOD_SYMBOLS, "mbti": TYPE16_COLORS}

def display_name(kind, x):
    """本文に出す表記（記号＋名前）。管理用の名前は変えない"""
    return DISPLAY_SYMBOLS[kind][x] + x

# 恋愛の場面（友だち・仕事の場面は入れない）
SCENES = ["片思い中", "気になり始めた頃", "初デート", "付き合いたて", "長く付き合っている",
          "ケンカしたあと", "LINEのやりとり", "記念日", "久しぶりに会う日", "告白を考えているとき"]

def names(kind):
    return {"zodiac": list(SIGNS), "blood": list(BLOODS), "mbti": TYPES16}[kind]

def traits(kind, x):
    if kind == "zodiac": return SIGNS[x][1]
    if kind == "blood": return BLOODS[x]
    return "・".join(LETTERS[c] for c in x)

def _h(key):
    return int(hashlib.sha256(f"{SALT}:{key}".encode()).hexdigest(), 16)

# 星座の元素の関係（伝統的な見方）: 同じ元素／相性のよい元素（火と風、地と水）／ふつう（火と地、風と水）／ぶつかりやすい（火と水、地と風）
_GOOD = {frozenset(p) for p in [("火", "風"), ("地", "水")]}
_NEUTRAL = {frozenset(p) for p in [("火", "地"), ("風", "水")]}

def element_relation(a, b):
    ea, eb = SIGNS[a][0], SIGNS[b][0]
    if ea == eb: return 80, f"同じ「{ea}」の元素どうしで、感覚が近い"
    s = frozenset((ea, eb))
    if s in _GOOD: return 88, f"「{ea}」と「{eb}」は、相性のよい元素どうし"
    if s in _NEUTRAL: return 70, f"「{ea}」と「{eb}」は、違いがあるぶん新鮮な組み合わせ"
    return 62, f"「{ea}」と「{eb}」は、ぶつかりやすい元素。違いを楽しめれば刺激的"

def score(kind, a, b):
    """同じ組み合わせは、いつでも同じ点数（星座は元素の関係を土台にして、組み合わせごとの差をつける）"""
    order = names(kind)
    if order.index(a) > order.index(b): a, b = b, a   # 主役と相手が入れ替わっても、同じ組み合わせは同じ点数にする
    h = _h(f"{kind}|{a}|{b}")
    if kind == "zodiac":
        base = element_relation(a, b)[0]; spread = 6
    else:
        base = 75; spread = 20
    return max(55, min(99, base + (h % (spread * 2 + 1)) - spread))

def band(s):
    if s >= 85: return "とても相性がよい"
    if s >= 70: return "いい感じ"
    if s >= 60: return "気をつけると伸びる"
    return "違いが大きいぶん刺激がある"

def info(item):
    """書く役に渡す材料"""
    k, a, b = item["kind"], item["a"], item["b"]; s = score(k, a, b)
    da, db = display_name(k, a), display_name(k, b)
    return {"kind": k, "kind_name": KIND_NAME[k], "a": da, "b": db, "score": s, "band": band(s),
            "traits_a": traits(k, a), "traits_b": traits(k, b),
            "note": element_relation(a, b)[1] if k == "zodiac" else ""}

def pick_scene(item, recent=()):
    """場面は、組み合わせ・周回で決まる（同じ組み合わせの2周目は別の場面）。直近3本と同じ場面は避ける"""
    i = (_h(f"scene|{item['kind']}|{item['a']}|{item['b']}") + item["round"] * 3 + item["cycle"] * 5) % len(SCENES)
    for k in range(len(SCENES)):
        s = SCENES[(i + k) % len(SCENES)]
        if s not in list(recent)[-3:]: return s
    return SCENES[i]

# ---------------- 進み具合の保存 ----------------
def _load():
    p = ROOT / STATE
    d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    d.setdefault("queue", []); d.setdefault("seg", 0); d.setdefault("fails", {}); d.setdefault("done", 0)
    return d

def _save(d):
    p = ROOT / STATE; p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")

def _segments():
    """設定の kinds を、rounds回ぶん並べた「区間」の一覧。最後まで行ったら先頭に戻る"""
    segs = []
    for k in load("config/settings.yaml")["love"]["kinds"]:
        for r in range(int(k.get("rounds", 1))): segs.append((k["kind"], r))
    return segs

def _fill(d, n):
    """待ち行列がn個に足りなければ、次の区間（1種類を出し切る1周ぶん）を足す。順番は区間ごとに固定の並べ替え"""
    segs = _segments()
    while len(d["queue"]) < n:
        no = d["seg"]; kind, r = segs[no % len(segs)]; cycle = no // len(segs)
        combos = list(itertools.combinations_with_replacement(names(kind), 2))
        random.Random(f"{SALT}|{kind}|{r}|{cycle}").shuffle(combos)
        d["queue"] += [{"id": f"{kind}|{a}|{b}|{r}|{cycle}", "kind": kind, "a": a, "b": b, "round": r, "cycle": cycle}
                       for a, b in combos]
        d["seg"] += 1

def peek(n):
    """次に出す組み合わせをn個（まだ進めない）"""
    d = _load(); _fill(d, n); _save(d)
    return d["queue"][:n]

def finish(approved, rejected):
    """公開できる投稿ができた組み合わせは済みにする。止まった組み合わせは後ろに回して、2回止まったら飛ばす"""
    d = _load(); q = d["queue"]
    for it in approved:
        q[:] = [x for x in q if x["id"] != it["id"]]; d["done"] += 1
    for it in rejected:
        d["fails"][it["id"]] = d["fails"].get(it["id"], 0) + 1
        q[:] = [x for x in q if x["id"] != it["id"]]
        if d["fails"][it["id"]] < 2: q.append(it)
        else: print("2回止まったため、この組み合わせは飛ばす:", it["id"])
    _save(d)
