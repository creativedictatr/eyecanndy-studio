"""The brief file, and the four presets that put facts on the screen.

Nothing may appear in a video that the person did not say or write.
"""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest
from PIL import ImageChops
from test_plan_text import draw

from eyecanndy import atlas_bridge, autoedit, autoplan, core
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


# --- realtor_3d -----------------------------------------------------------------------------

LISTING = {
    "en": "Headline: Sea-view terrace residence in the old harbour district\nPrice: $1,250,000 (negotiable)\nArea: 145 m²\nRooms: 3+1\nLocation: Urla, close to the marina\nFloor: Garden duplex\nFeatures: Smart home, Terrace\nCTA: Book a private viewing\nAgent: Harbour Homes\nPhone: +90 555 000 0000",
    "tr": "Başlık: Deniz manzaralı yenilenmiş 3+1 daire Kadıköy\nFiyat: 12.500.000 TL (pazarlık payı vardır)\nMetrekare: 145 m²\nOda: 3+1\nKonum: Kadıköy, İstanbul\nKat: Bahçe dubleksi\nÖzellikler: Akıllı ev, Teras\nCTA: Hemen randevu alın\nDanışman: Moda Emlak\nTelefon: +90 555 000 0000",
}
WANTED = {
    "en": ["Sea-view terrace residence in the old harbour district", "$1,250,000 (negotiable)", "145 m²", "3+1", "Urla, close to the marina", "Garden duplex", "Smart home", "Terrace", "Book a private viewing", "Harbour Homes", "+90 555 000 0000"],
    "tr": ["Deniz manzaralı yenilenmiş 3+1 daire Kadıköy", "12.500.000 TL (pazarlık payı vardır)", "145 m²", "3+1", "Kadıköy, İstanbul", "Bahçe dubleksi", "Akıllı ev", "Teras", "Hemen randevu alın", "Moda Emlak", "+90 555 000 0000"],
}
TOUR = {"en": "This bright home has a terrace with a sea view. Come and see it with your own eyes.", "tr": "Bu aydınlık evin denize bakan bir terası var. Gelin ve kendi gözünüzle görün."}
BUILT = {"rib0", "orb0", "col0", "col1", "pod0"}


def flat(plan: dict) -> str:
    return re.sub(r"[ |]+", " ", shown(plan))


def in_turn(plan: dict) -> None:
    """The panels share one place, so they follow each other. Room names have a lane of their own above them."""
    for lane in ([e for e in panels(plan) if e["id"].startswith("room_")], [e for e in panels(plan) if not e["id"].startswith("room_")]):
        for a, b in itertools.pairwise(lane):
            assert a["t_out"] <= b["t_in"], (a["id"], b["id"])


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("language", ["en", "tr"])
@pytest.mark.parametrize("talk", [False, True])
def test_realtor_shows_the_whole_listing(size, language, talk) -> None:
    plan = plan_for("realtor_3d", LISTING[language], TOUR[language] if talk else "", seconds=24, size=size)
    for want in WANTED[language]:
        assert want in flat(plan), (want, shown(plan))
    assert "warnings" not in plan
    in_turn(plan)


def test_realtor_uses_the_language_of_the_listing_and_adds_no_claims() -> None:
    deck = next(e for e in plan_for("realtor_3d", LISTING["tr"], seconds=24)["elements"] if e["type"] == "orbit_cards")
    assert [c["title"] for c in deck["cards"]] == ["Fiyat", "Alan", "Oda", "Konum"]
    assert not any("badge" in c or "sub" in c for c in deck["cards"])
    forced = plan_for("realtor_3d", "Language: tr\nPrice: $5\nArea: 90 m²", seconds=8)
    assert "Fiyat" in shown(forced) and "Price" not in shown(forced)
    own = plan_for("realtor_3d", "Cards: Price = $5 [Reduced] | Lot = 500 m²", seconds=8)
    assert "Reduced" in shown(own) and [c["title"] for c in next(e for e in own["elements"] if e["type"] == "orbit_cards")["cards"]] == ["Price", "Lot"]


def test_every_card_comes_to_the_front_once() -> None:
    deck = next(e for e in plan_for("realtor_3d", LISTING["en"], seconds=24)["elements"] if e["type"] == "orbit_cards")
    stops = [c["t"] for c in deck["cards"]]
    assert stops[0] == deck["t_in"] and all(b - a >= 0.9 for a, b in itertools.pairwise([*stops, deck["t_out"]]))


def test_realtor_names_what_does_not_fit_and_keeps_the_phone() -> None:
    plan = plan_for("realtor_3d", LISTING["en"], seconds=5)
    assert "+90 555 000 0000" in flat(plan)
    lost = [name for name, probe in (("Location", "Urla"), ("Floor", "duplex"), ("Features", "Smart home")) if probe not in flat(plan)]
    assert lost and all(name in notes(plan) for name in lost), notes(plan)
    many = LISTING["en"].replace("Smart home, Terrace", "Smart home, Terrace, Parking")
    assert [notes(plan_for("realtor_3d", many, seconds=s)).count("Features") for s in (5, 6, 7)] == [1, 1, 1], "a line is named once"


def test_realtor_room_names_are_whole_and_late_ones_are_named() -> None:
    long = "Living room with the open kitchen and the terrace"
    plan = plan_for("realtor_3d", f"Headline: Two homes\nCallouts: 0.4=Hall; 1.5={long}; 4=Bath; 4.2=Garden; 60=Roof", seconds=8)
    rooms = {e["id"]: flat({"elements": [e]}) for e in plan["elements"] if e["id"].startswith("room_")}
    assert rooms["room_0"] == "Hall" and rooms["room_1"] == long and rooms["room_3"] == "Garden"
    assert "4=Bath" in notes(plan) and "60=Roof" in notes(plan) and "room_4" not in rooms
    in_turn(plan)


def test_realtor_without_anything_claims_nothing_and_says_what_to_add() -> None:
    plan = plan_for("realtor_3d", seconds=4)
    assert not re.search(r"\d", shown(plan)) and "Price:" in notes(plan) and "Phone:" in notes(plan)


def test_realtor_cards_take_what_was_said() -> None:
    plan = plan_for("realtor_3d", said="Bu daire 145 m² ve 3+1 fiyatı 4.250.000 TL olarak belirlendi. Bizi hemen arayın.")
    deck = next(e for e in plan["elements"] if e["type"] == "orbit_cards")
    assert {c["title"]: c["value"].replace("\u00a0", " ") for c in deck["cards"]} == {"Fiyat": "4.250.000 TL", "Alan": "145 m²", "Oda": "3+1"}


# --- vox_collage ----------------------------------------------------------------------------

HISTORY = "Headline: The last tram of the city\nPrice: $4.50\nCards: 1912 = The first tram | 1961 = The last one | Fare = 25 kuruş | Line 34 = Beşiktaş to Fatih | Depot = Closed\nCTA: Read the story"


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("said", ["", "We found the old city records in a basement. Nobody had opened them since then."])
def test_the_collage_shows_the_whole_brief(size, said) -> None:
    plan = plan_for("vox_collage", HISTORY, said, seconds=20, size=size)
    for want in ("The last tram of the city", "$4.50", "1912", "The first tram", "25 kuruş", "Beşiktaş to Fatih", "Depot", "Closed", "Read the story"):
        assert want in flat(plan), (want, shown(plan))
    assert "warnings" not in plan
    in_turn(plan)


@pytest.mark.parametrize("said", ["We found the old city records in a basement. Nobody had opened them.", "Şehrin eski kayıtlarını bir bodrumda bulduk. Kimse onları açmamıştı."])
def test_the_collage_writes_only_what_was_said(said) -> None:
    plan = plan_for("vox_collage", said=said)
    heard = {core.fold_key(w).strip(".") for w in said.split()}
    assert any(e["type"] == "collage_scene" for e in plan["elements"])
    assert all(core.fold_key(w).strip(".…") in heard for w in flat(plan).split()), shown(plan)


def test_a_long_first_sentence_ends_in_an_ellipsis_in_the_collage() -> None:
    said = "We found the old city records in a basement that nobody had opened since the last tram left the depot in winter."
    scene = next(e for e in plan_for("vox_collage", said=said)["elements"] if e["type"] == "collage_scene")
    head = scene["headline"].replace("\u00a0", " ")
    assert head.endswith("…") and said.startswith(head[:-1]) and said[len(head) - 1] == " "


def test_the_collage_is_in_front_of_a_speaker() -> None:
    words, who = spoken("We found the old city records in a basement."), {"head_top": 346, "bottom": 1824, "cx": 540, "face_rows": [384, 806], "probe": 538}
    for extra, layer in (({"head_w": 345}, "front"), ({}, "back")):
        plan = autoplan.make_plan(words, 120, 30.0, (1080, 1920), {**who, **extra}, {}, explicit={"format": "vox_collage"})
        assert {e["layer"] for e in plan["elements"] if e["type"] == "collage_scene"} == {layer}


def test_a_collage_without_facts_or_speech_says_what_to_add() -> None:
    assert plan_for("vox_collage")["elements"] == [] and "Cards:" in notes(plan_for("vox_collage"))
    only = plan_for("vox_collage", "Headline: The last tram")
    assert "The last tram" in flat(only) and "Cards:" in notes(only)


# --- podcast_16x9 ---------------------------------------------------------------------------

TALK = "We found the old city records in a basement. Nobody had opened them since nineteen sixty one and it changed our work."
GUEST = "Speaker: Prof. Dr. Ayşe Yılmaz\nRole: Historian and author\nHeadline: İstanbul'un arşivi\nCTA: Listen to the whole talk\nPhone: 0555 000 00 00"


@pytest.mark.parametrize("size", [(1920, 1080), (1280, 720), (1080, 1080), (960, 540)])
def test_the_podcast_bar_shows_the_speaker_and_the_first_sentence(size) -> None:
    plan = plan_for("podcast_16x9", GUEST, TALK, seconds=10, size=size)
    text = flat(plan)
    for want in ("Prof. Dr. Ayşe Yılmaz", "Historian and author", "Listen to the whole talk", "0555 000 00 00"):
        assert want in text, (want, text)
    assert "İSTANBUL'UN ARŞİVİ" in text or "İstanbul'un arşivi" in text
    assert "warnings" not in plan
    in_turn(plan)


def test_the_podcast_bar_is_left_out_without_a_name() -> None:
    plan = plan_for("podcast_16x9", said=TALK, size=(1920, 1080))
    assert shown(plan) == "" and "Speaker:" in notes(plan)
    words = spoken(TALK)
    who = {"head_top": 194, "bottom": 1026, "cx": 960, "face_rows": [216, 454], "probe": 302}
    named = autoplan.make_plan(words, 240, 30.0, (1920, 1080), who, {"person_card": {"name": "Ada Demir", "handle": "@ada"}}, explicit={"format": "podcast_16x9"})
    assert "Ada Demir" in flat(named) and "@ada" in flat(named), "the name of the profile is a name the person gave"


def test_podcast_captions_stay_clear_of_the_bar() -> None:
    plan = plan_for("podcast_16x9", GUEST, TALK, size=(1920, 1080))
    bar = next(e for e in plan["elements"] if e["type"] == "podcast_frame")
    for c in (e for e in plan["elements"] if e["type"] == "lead"):
        assert c["y"] + 0.75 * c["size"] <= bar["y"] - bar["h"] / 2, c["id"]


# --- all four -------------------------------------------------------------------------------


@pytest.mark.parametrize("preset", ["ad_pro", "realtor_3d", "vox_collage", "podcast_16x9"])
def test_no_preset_invents_a_fact(preset) -> None:
    size = (1920, 1080) if preset == "podcast_16x9" else (1080, 1920)
    for said in ("", "We walked along the shore and talked about nothing special."):
        text = shown(plan_for(preset, said=said, size=size))
        assert not re.search(r"\d|verified|included|on air|studio|featured|source", text, re.IGNORECASE), text


@pytest.mark.parametrize("preset", sorted(autoplan.FORMATS))
def test_a_line_the_preset_has_no_place_for_is_named(preset) -> None:
    brief = "Headline: Big day\nPrice: $5\nSpeaker: Ada\nCallouts: 1=Hall\nTarget: 900 orders\nClock: Delivery = 30 min"
    plan = plan_for(preset, brief, "We open the doors today.", seconds=16, size=(1920, 1080) if preset == "podcast_16x9" else (1080, 1920))
    for name, probe in (("Headline", "big day"), ("Price", "$5"), ("Speaker", "ada"), ("Callouts", "hall"), ("Target", "900 orders"), ("Clock", "30 min")):
        assert probe in flat(plan).lower() or name in notes(plan), (preset, name, notes(plan))


def test_the_transition_on_the_command_line_wins_over_the_brief() -> None:
    brief = "Transition: slide"
    cuts = {"cuts": [2.0]}
    assert plan_for("story", brief, TALK, **cuts)["transitions"], "the brief is used when nothing else is said"
    for none in ("none", "fade", "cut"):
        assert not plan_for("story", brief, TALK, explicit={"transition": none}, **cuts).get("transitions"), none


@pytest.mark.parametrize("size", [(360, 640), (540, 960), (1080, 1920), (1920, 1080)], ids=lambda s: f"{s[0]}x{s[1]}")
def test_no_panel_leaves_the_safe_area_while_it_comes_stays_or_goes(size, tmp_path) -> None:
    jobs = []
    for language, talk in (("en", ""), ("tr", TOUR["tr"])):
        rooms = "\nCallouts: 0.4=Hall; 2.5=Living room with the open kitchen and the terrace; 9=Garden"
        made = [plan_for("realtor_3d", LISTING[language] + rooms, talk, seconds=24, size=size, cuts=[8.0])]
        made += [plan_for("vox_collage", HISTORY, talk, seconds=20, size=size), plan_for("ad_pro", BAKERY, talk, seconds=16, size=size)]
        made += [plan_for("podcast_16x9", GUEST, talk or TALK, seconds=10, size=size)] if size[0] > size[1] else []
        for p in made:
            at = {round(t, 3) for e in panels(p) for t in (e["t_in"] + 0.1, (e["t_in"] + e["t_out"]) / 2, e["t_out"] - 0.12, e["t_out"] - 0.05)}
            jobs.append((p, sorted(t for t in at if 0 <= t < p["duration"])))
    for p, t, back, front in draw(jobs, tmp_path):
        both = ImageChops.lighter(back.getchannel("A"), front.getchannel("A"))
        px = core.outside_safe(core.camera_alpha(both, p["camera"], t), tuple(p["qa"]["safe"]))
        assert px == 0, (p["format"], t, px, [e["id"] for e in p["elements"] if e["t_in"] <= t < e["t_out"]])


NOT_SHOWN = {"id", "font", "style", "type", "layer", "preset", "mode", "gradient", "glow", "tint", "color", "accent"}


def _shown(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k, v in value.items() if k not in NOT_SHOWN for s in _shown(v)]
    return [s for v in value for s in _shown(v)] if isinstance(value, list) else []


@pytest.mark.parametrize("spoken", [True, False])
@pytest.mark.parametrize("fmt", sorted(autoplan.FORMATS))
def test_no_preset_shows_a_word_that_nobody_said(fmt: str, spoken: bool) -> None:
    said = "We bake bread by hand every morning. Our kitchen opens at seven and closes when the last loaf is gone." if spoken else ""
    words = [{"w": w, "t0": round(0.3 + i * 0.35, 2), "t1": round(0.6 + i * 0.35, 2)} for i, w in enumerate(said.split())]
    w, h = autoedit.default_size(fmt)
    plan = autoplan.make_plan(words, 270, 30.0, (w, h), autoedit._default_person(w, h), {}, [], explicit={"format": fmt})
    known = set(re.findall(r"\w+", said.casefold()))
    assert [s for e in plan["elements"] for s in _shown(e) if not set(re.findall(r"\w+", s.casefold())) <= known] == []
    assert bool(plan["elements"]) == spoken


@pytest.mark.parametrize(
    ("said", "price"),
    [
        ("The taxes are only $3,200 a year. The price is $450,000 today.", "$450,000"),
        ("It is listed at $450,000 and taxes are $3,200.", "$450,000"),
        ("Modern residence at $950,000.", "$950,000"),
        ("Fiyatı 4.250.000 TL, aidat 1.200 TL.", "4.250.000 TL"),
        ("Bu ev 4.250.000 TL fiyatla satışta.", "4.250.000 TL"),
        ("We spent $50,000 on the kitchen.", None),
        ("The rent is $3,000 a month.", None),
        ("The price was $500,000 last spring.", None),
        ("The price is $450,000. The price is $470,000.", None),
        ("Depozito 20.000 TL.", None),
        ("The asking price for this home is now $450,000.", "$450,000"),
        ("Priced at just $450,000.", "$450,000"),
        ("Bu evin fiyatı sadece 4.500.000 TL.", "4.500.000 TL"),
        ("The price dropped $20,000 since March.", None),
        ("The price includes $5,000 of furniture.", None),
        ("Price is not $900,000 as you might think.", None),
        ("For sale with a $2,000 cashback.", None),
        ("The asking price of the parking space is $18,000.", None),
        ("The house next door is for sale at $700,000.", None),
        ("Fiyat 4.500.000 TL değil.", None),
    ],
)
def test_only_a_sum_that_is_called_the_price_becomes_the_price(said: str, price: str | None) -> None:
    facts = {label: value for _, label, value in autoplan._spoken_facts(spoken(said), set(), False)}
    assert facts.get("Price") == price


def test_the_garden_is_not_the_home_and_two_sizes_are_none() -> None:
    def area(said: str) -> str | None:
        return {label: value for _, label, value in autoplan._spoken_facts(spoken(said), set(), False)}.get("Area")

    assert area("The garden has 500 m². The home has 145 m².") == "145 m²"
    assert area("One home has 145 m². The other has 90 m².") is None


def test_the_rooms_of_one_floor_are_not_the_layout() -> None:
    def rooms(said: str) -> str | None:
        return {label: value for _, label, value in autoplan._spoken_facts(spoken(said), set(), False)}.get("Layout")

    assert rooms("There are 2 bedrooms downstairs.") is None
    assert rooms("The home has 3 bedrooms.") == "3 bedrooms"


@pytest.mark.parametrize(("said", "shown"), [("The link is in bio", True), ("The link isn't in bio", False), ("The link is not in my bio", False)])
def test_a_link_that_is_not_in_the_bio_is_not_announced(said: str, shown: bool) -> None:
    assert bool(autoplan.call_to_action(spoken(said))) is shown


@pytest.mark.parametrize("head", [0.12, 0.2, 0.28, 0.35])
def test_glow_puts_no_word_on_the_screen_that_nobody_said(head: float) -> None:
    said = "January 12 is the day we open the doors of our new bakery for everybody in town."
    person = {"head_top": round(head * 1920), "bottom": 1824, "cx": 540, "face_rows": [round((head + 0.02) * 1920), round((head + 0.12) * 1920)], "probe": round((head + 0.07) * 1920)}
    plan = autoplan.make_plan(spoken(said), 300, 30.0, (1080, 1920), person, {}, direction=parse(""), explicit={"format": "glow"})
    text = json.dumps(plan["elements"], ensure_ascii=False)
    assert "Speaking" not in text and "2026" not in text


def test_a_quotation_needs_somebody_who_said_it() -> None:
    plan = plan_for("podcast_16x9", "Speaker: Ana Lee\nHeadline: Bread at dawn", size=(1920, 1080))
    assert [e for e in plan["elements"] if e.get("quote") == "Bread at dawn"] == []
