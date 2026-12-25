"""The brief file, and the four presets that put facts on the screen.

Nothing may appear in a video that the person did not say or write.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from eyecanndy import atlas_bridge
from eyecanndy.errors import UserError

parse = atlas_bridge.parse_direction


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
