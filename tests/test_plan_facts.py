"""The brief file, and the four presets that put facts on the screen.

Nothing may appear in a video that the person did not say or write.
"""

from __future__ import annotations

import itertools
import re
from pathlib import Path

import pytest

from eyecanndy import atlas_bridge, autoplan, core
from eyecanndy.errors import UserError

parse = atlas_bridge.parse_direction
SIZES = [(1080, 1920), (1080, 1350), (540, 960), (1920, 1080)]


def spoken(text: str, start: float = 0.1, each: float = 0.3) -> list[dict]:
    out, t = [], start
    for w in text.split():
        out.append({"w": w, "t0": round(t, 2), "t1": round(t + each * 0.8, 2)})
        t += each + (0.25 if w[-1] in ".?!" else 0.0)
    return out


def plan_for(preset: str, brief: str = "", said: str = "", *, seconds: float = 6.0, size: tuple[int, int] = (1080, 1920), **kw) -> dict:
    """A plan that keeps the rules every plan has to keep."""
    w, h = size
    person = {"head_top": round(0.18 * h), "bottom": round(0.95 * h), "cx": round(0.5 * w), "face_rows": [round(0.20 * h), round(0.42 * h)], "probe": round(0.28 * h)}
    words = spoken(said)
    n = round(max(seconds, (words[-1]["t1"] + 0.5) if words else 0.0) * 30)
    plan = autoplan.make_plan(words, n, 30.0, size, person, {}, direction=parse(brief + "\n"), explicit={"format": preset, **kw.pop("explicit", {})}, **kw)
    assert core.validate_plan(plan, n, len(words)) == []
    assert [r for r in core.sync_table(plan["elements"], words, 30.0) if not r["ok"]] == []
    assert core.concurrency(plan["elements"], 30.0, n)[0] <= core.MAX_CONCURRENT
    return plan


def shown(plan: dict) -> str:
    """Every word the panels draw; the captions, which repeat the speech, are left out."""
    texts: list[str] = []

    def walk(value: object, key: str = "") -> None:
        if isinstance(value, dict):
            if value.get("widget") == "balance":
                texts.append(f"{value['prefix']}{value['target']:.0f}{value['suffix']}")
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif isinstance(value, str) and key in ("text", "headline", "accent", "title", "value", "badge", "sub", "label", "caption", "query", "user", "speaker", "role", "quote", "tag"):
            texts.append(value)

    walk([e for e in plan["elements"] if e["type"] != "lead"])
    return " | ".join(texts).replace("\u00a0", " ")


def notes(plan: dict) -> str:
    return " ".join(plan.get("warnings", []))


def panels(plan: dict) -> list[dict]:
    """The panels that share one place: everything in front except captions."""
    return sorted((e for e in plan["elements"] if e["layer"] != "back" and e["type"] != "lead"), key=lambda e: e["t_in"])


# --- the brief file -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    ["Price: $5", "Price : $5", "PRICE:$5", "- Price: $5", "* **Price:** $5", "**Price**: $5", "**Price:** **$5**", "**Price: $5**", "2. Price: $5", "__Price:__ $5", "> Price: $5", "\ufeffPrice: $5"],
)
def test_a_key_line_is_read_the_way_people_write_it(line: str) -> None:
    d = parse(f"{line}\n")
    assert d.get("price") == "$5" and "unread" not in d, d


def test_every_spelling_of_a_key_reaches_its_field() -> None:
    d = parse("m²: 90\nADRES: Moda Caddesi 5\nBASLIK: Deniz\nÖZELLİKLER: Teras; 3,5 m tavan, Otopark\nKonuşmacı: Ayşe\nÜnvan: Mimar")
    assert (d["area"], d["location"], d["headline"], d["speaker"], d["role"]) == ("90", "Moda Caddesi 5", "Deniz", "Ayşe", "Mimar")
    assert d["features"] == ["Teras", "3,5 m tavan", "Otopark"]
    assert "unread" not in d


def test_callout_times_accept_a_decimal_comma_and_minutes() -> None:
    def times(value: str) -> list[tuple[float, str]]:
        return [(c["t"], c["label"]) for c in parse(f"Callouts: {value}\n")["callouts"]]

    assert times("0,4=Dış Cephe; 2,5=Salon") == [(0.4, "Dış Cephe"), (2.5, "Salon")]
    assert times("0,4=Salon, 2,2=Mutfak, 4=Teras") == [(0.4, "Salon"), (2.2, "Mutfak"), (4.0, "Teras")]
    assert times("0:03=Exterior, 1:05=Garden") == [(3.0, "Exterior"), (65.0, "Garden")]
    assert times("0.3=Kitchen, dining, 2: Terrace | 5s = Garden") == [(0.3, "Kitchen, dining"), (2.0, "Terrace"), (5.0, "Garden")]


def test_values_come_back_whole() -> None:
    long = "12.500.000 TL (pazarlık payı vardır, takas olur)"
    label = "Living room with the open kitchen and the terrace"
    d = parse(f"Cards: Fiyat: {long} [Bahçeli müstakil ev] | Lot = 500 m²\nCallouts: 0.4={label}\n")
    assert d["cards"] == [{"title": "Fiyat", "value": long, "badge": "Bahçeli müstakil ev"}, {"title": "Lot", "value": "500 m²"}]
    assert d["callouts"] == [{"t": 0.4, "label": label}]


@pytest.mark.parametrize(
    ("brief", "unread"),
    [
        ("Cards: |", "Cards: |"),
        ("Callouts: soon", "Callouts: soon"),
        ("Callouts: Hall, 2=Garden", "Callouts: Hall"),
        ("Widgets: balance, banana", "Widgets: banana"),
        ("Language: Klingon", "Language: Klingon"),
        ("Clock: ", None),
        ("Chart: Sales", "Chart: Sales"),
        ("Comments: |", "Comments: |"),
        ("Price $500,000", "Price $500,000"),
        ("- **Fiyat** 5 TL", "- **Fiyat** 5 TL"),
        ("Größe: 5", "Größe: 5"),
        ("Price: $1\nPrice: $2", "Price: $1"),
        ("# Price: $5", None),
        ("Two bright rooms near the sea", None),
    ],
)
def test_a_line_that_is_not_used_comes_back(brief: str, unread: str | None) -> None:
    assert parse(brief + "\n").get("unread", []) == ([unread] if unread else [])


def test_list_keys_may_be_spread_over_several_lines() -> None:
    d = parse("Feature: Pool\nFeature: Garden\nCallouts: 3=Salon\nCallouts: 1=Hall\n")
    assert d["features"] == ["Pool", "Garden"] and [c["label"] for c in d["callouts"]] == ["Hall", "Salon"]
    assert "unread" not in d


def test_the_brief_file_is_utf8_or_says_what_to_do(tmp_path: Path) -> None:
    brief = tmp_path / "yon.md"
    brief.write_bytes("\ufeffFiyat: 5 TL\n".encode())
    assert parse(brief)["price"] == "5 TL"
    for raw in ("Fiyat: 5 TL\nBaşlık: Şehir\n".encode("cp1254"), "Fiyat: 5 TL\n".encode("utf-16")):
        brief.write_bytes(raw)
        with pytest.raises(UserError, match=r"yon\.md.*UTF-8"):
            parse(brief)
    with pytest.raises(UserError, match=r"missing\.md"):
        parse(tmp_path / "missing.md")
    with pytest.raises(UserError, match=tmp_path.name):
        parse(tmp_path)


def test_language_comes_from_its_line_or_from_turkish_keys() -> None:
    assert [parse(b).get("language") for b in ("Dil: tr", "Language: Türkçe", "Language: English", "Dil: İngilizce")] == ["tr", "tr", "en", "en"]
    assert parse("Format: realtor_3d\nFiyat: 5 TL").get("language") == "tr"
    assert parse("Language: en\nFiyat: 5 TL").get("language") == "en"
    assert "language" not in parse("Format: realtor_3d\nPrice: 5 TL\nCTA: Ara")


def test_widget_lines_carry_their_own_data() -> None:
    d = parse(
        "Search: best bakery near me\n"
        "Clock: Delivery = 30 min\n"
        "Chart: Orders per month | Jan = 1.200 | Feb: 2.400\n"
        "Chat: Is it open on Sunday? | Yes, from nine to five\n"
        "Comments: @ayse: The best bread in town | Really fresh\n"
    )
    assert d["search"] == "best bakery near me"
    assert d["clock"] == {"headline": "Delivery", "value": "30 min"}
    assert d["chart"] == {"headline": "Orders per month", "bars": [{"label": "Jan", "value": "1.200"}, {"label": "Feb", "value": "2.400"}]}
    assert d["chat"] == [{"from": "in", "text": "Is it open on Sunday?"}, {"from": "out", "text": "Yes, from nine to five"}]
    assert d["comments"] == [{"user": "@ayse", "text": "The best bread in town"}, {"user": "", "text": "Really fresh"}]
    assert parse("Saat: 10:00-19:00\n")["clock"] == {"headline": "Saat", "value": "10:00-19:00"}


# --- amounts of money -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "shown", "value", "currency"),
    [
        ("Bu daire 48.500 TL aylık kira", "48.500 TL", 48_500, "₺"),
        ("Yeni daire ₺48.500 kira istiyor.", "₺48.500", 48_500, "₺"),
        ("Dükkan ayda $4.200 gelir getiriyor", "$4.200", 4_200, "$"),
        ("The laptop is only €1.299,50", "€1.299,50", 1_299.5, "€"),
        ("The laptop is only €1,299.50.", "€1,299.50", 1_299.5, "€"),
        ("Bugün 4.200 lira kazandık", "4.200 lira", 4_200, "₺"),
        ("Fiyatı 2,5 milyon TL'ye düştü", "2,5 milyon TL", 2_500_000, "₺"),
        ("Bu ev 12 milyon 500 bin liraya satıldı", "12 milyon 500 bin lira", 12_500_000, "₺"),
        ("We made $2.5M in May", "$2.5M", 2_500_000, "$"),
        ("It sold for 1.2 million dollars", "1.2 million dollars", 1_200_000, "$"),
        ("Kahve 5 dolar, çay 2 TL", "5 dolar", 5, "$"),
        ("TL 500 yeter", "TL 500", 500, "₺"),
        ("Bread for £4.50 a loaf", "£4.50", 4.5, "£"),
        ("Toplam 900€.", "900€", 900, "€"),
        ("750 BİN TL PEŞİNAT", "750 BİN TL", 750_000, "₺"),
    ],
)
def test_an_amount_is_read_as_it_was_meant(said: str, shown: str, value: float, currency: str) -> None:
    got = autoplan._amounts(said.split())[0]
    assert (got.text, got.value, got.currency) == (shown, pytest.approx(value), currency)
    words = said.split()
    assert "".join(words[got.first : got.last + 1]).startswith(shown.replace(" ", "")), "the word numbers must point at the amount"


@pytest.mark.parametrize(
    "said",
    [
        "Open every day from nine to five",
        "We have 48.500 followers",
        "It costs $20 to $30",
        "Fiyatı 20-30 dolar",
        "20 ile 30 lira arası",
        "between 2 and 3 million dollars",
        "$20 - $30 a month",
        "the price is $1.299.50 today",
        "on iki milyon 500 bin TL",
        "2 buçuk milyon TL",
        "5 hundred dollars",
        "a 45 m² flat with 3 rooms",
        "Try 5 European recipes",
        "saat 12 500 TL",
        "Dolar 45 oldu",
    ],
)
def test_no_figure_when_the_amount_is_not_clear(said: str) -> None:
    assert autoplan._amounts(said.split()) == []


# --- ad_pro ---------------------------------------------------------------------------------

SAMPLES = r"Net Impact|10,?000|exact editing|2\.4 min|Edit Time|Watch Retention|Which tool|Eyecanndy|LUFS|@editor|STOP SCROLLING"
BAKERY = "Headline: Fresh bread every morning\nPrice: £4.50\nFeatures: Sourdough, Oat rolls, Baked by hand\nCTA: Order today\nPhone: 0555 000 00 00"


@pytest.mark.parametrize(
    "said",
    ["", "Our bakery makes fresh bread every morning.", "Open every day from nine to five.", "Our new coffee tastes great today", "We grew by 40 % in one hour", "Bu daire çok güzel ve her gün açık."],
)
def test_ad_pro_never_shows_a_figure_or_a_message_nobody_gave(said: str) -> None:
    plan = plan_for("ad_pro", said=said)
    assert not re.search(SAMPLES, shown(plan)), shown(plan)
    assert not [e for e in plan["elements"] if e["type"] == "ad_widget"]


@pytest.mark.parametrize(
    ("said", "amount", "first_word"),
    [
        ("Bu daire 48.500 TL aylık kira ile sizin.", "48.500 TL", "48.500"),
        ("Yeni daire ₺48.500 kira istiyor.", "₺48.500", "₺48.500"),
        ("The laptop is only €1.299,50 this week.", "€1.299,50", "€1.299,50"),
        ("Dükkan ayda $4.200 gelir getiriyor.", "$4.200", "$4.200"),
    ],
)
def test_ad_pro_shows_a_spoken_amount_as_it_was_said_and_when_it_was_said(said: str, amount: str, first_word: str) -> None:
    plan = plan_for("ad_pro", said=said)
    words = spoken(said)
    t0 = next(w["t0"] for w in words if w["w"] == first_word)
    panel = next(e for e in panels(plan) if amount in shown({"elements": [e]}))
    assert abs(panel["t_in"] - t0) < 0.1
    figures = re.findall(r"\d[\d.,]*", " ".join(shown({"elements": [e]}) for e in panels(plan)))
    assert figures == [re.search(r"\d[\d.,]*", amount).group()], "no other figure may appear"


def test_ad_pro_puts_every_line_of_the_brief_on_the_screen() -> None:
    brief = BAKERY + "\nAgent: Ada Bakery\nLocation: Moda\nTarget: 2,5 milyon TL\nSearch: best bread near me\nClock: Delivery = 30 min\nChart: Orders | Jan=1.200 | Feb=2.400\nChat: Open on Sunday? | Yes\nComments: @ayse: Lovely"
    plan = plan_for("ad_pro", brief, seconds=30)
    text = shown(plan)
    for want in ("Fresh bread every morning", "£4.50", "Sourdough", "Oat rolls", "Baked by hand", "Order today", "Ada Bakery", "Moda", "0555 000 00 00", "2,5 milyon TL", "best bread near me", "30 min", "Jan", "Open on Sunday?", "@ayse", "Lovely"):
        assert want in re.sub(r" \| ", " ", text) or want in text, (want, text)
    assert "warnings" not in plan


def test_ad_pro_names_what_the_clip_is_too_short_for() -> None:
    plan = plan_for("ad_pro", BAKERY + "\nClock: Delivery = 30 min\nSearch: best bread near me\nTarget: 900 orders", seconds=3)
    text = shown(plan)
    assert "£4.50" in text and "0555 000 00 00" in text and "Fresh" in text
    missing = [name for name, probe in (("Features", "Sourdough"), ("Clock", "30 min"), ("Search", "best bread"), ("Target", "900 orders")) if probe not in text]
    assert missing and all(name in notes(plan) for name in missing), notes(plan)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("said", ["", "Our bakery makes fresh bread. A loaf is only £4.50 today. How do you order it? Call us before noon and we bring it to you."])
def test_ad_pro_shows_one_panel_at_a_time(size: tuple[int, int], said: str) -> None:
    plan = plan_for("ad_pro", BAKERY + "\nWidgets: searchbar, clock\nSearch: best bread near me\nClock: Delivery = 30 min", said, seconds=12, size=size)
    for a, b in itertools.pairwise(panels(plan)):
        assert a["t_out"] <= b["t_in"], (a["id"], b["id"])


def test_a_widget_without_data_is_left_out_and_the_warning_says_which_line_to_add() -> None:
    plan = plan_for("ad_pro", "Widgets: balance, searchbar, bar_chart, clock, chat, comments\nCTA: Yorum yaz")
    assert not [e for e in plan["elements"] if e["type"] == "ad_widget"]
    for line in ("Target:", "Search:", "Chart:", "Clock:", "Chat:", "Comments:"):
        assert line in notes(plan), line


def test_the_price_of_the_brief_waits_for_the_moment_it_is_said() -> None:
    said = "Our bakery makes fresh bread every single morning. A loaf costs £4.50 in the shop. Come by."
    plan = plan_for("ad_pro", "Price: £4.50", said, seconds=9)
    t0 = next(w["t0"] for w in spoken(said) if w["w"] == "£4.50")
    prices = [e for e in panels(plan) if "£4.50" in shown({"elements": [e]})]
    assert len(prices) == 1 and abs(prices[0]["t_in"] - t0) < 0.1


def test_a_line_of_the_brief_goes_before_something_that_was_only_said() -> None:
    said = "Bu hafta yeni bir fırın açtık. Ekmek nasıl bu kadar taze kalıyor? Bir somun sadece 48,50 TL ve sıcak. Hemen uğrayın."
    brief = "Başlık: Her sabah taze ekmek\nFiyat: 48,50 TL\nÖzellikler: Ekşi maya, Taş fırın, El yapımı\nCTA: Sipariş ver\nTelefon: 0555 000 00 00"
    plan = plan_for("ad_pro", brief, said, size=(1920, 1080))
    assert "Ekşi maya" in shown(plan) and "warnings" not in plan
    alone = plan_for("ad_pro", "", said, size=(1920, 1080))
    assert "Ekmek nasıl bu kadar taze kalıyor?" in shown(alone), "without a brief the question is typed into a search bar"


def test_the_first_words_are_set_in_turkish_capitals_and_never_cut() -> None:
    title = next(e for e in plan_for("ad_pro", said="İstanbul içinde istediğiniz evi bulduk.")["elements"] if e["layer"] == "back")
    assert " ".join(w["text"] for w in title["words"]) == "İSTANBUL İÇİNDE İSTEDİĞİNİZ"
    words = [{**w, "t0": w["t0"] + 1.5, "t1": w["t1"] + 1.5} for w in spoken("Hello there my friends")]
    late = autoplan.make_plan(words, 270, 30.0, (1080, 1920), {"head_top": 346, "bottom": 1824, "cx": 540, "face_rows": [384, 806], "probe": 538}, {}, explicit={"format": "ad_pro"})
    assert [r for r in core.sync_table(late["elements"], words, 30.0) if not r["ok"]] == [], "a clip that starts with silence is in time too"
