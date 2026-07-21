"""
Magic Online (.dek) import/export. .dek is an XML format:

    <?xml version="1.0" encoding="utf-8"?>
    <Deck>
      <NetDeckID>0</NetDeckID>
      <PreconstructedDeckID>0</PreconstructedDeckID>
      <Cards CatID="0" Quantity="4" Sideboard="false" Name="Lightning Bolt" Annotation="0" />
      ...
    </Deck>

Note: `CatID` is MTGO's internal catalog id for a specific printing, which
this app does not have access to. We write CatID="0" for every card, which
the real MTGO client resolves by name when you re-import -- this is a
known limitation of any generator outside Wizards' own catalog.
"""
import xml.etree.ElementTree as ET
from xml.dom import minidom

from ..schemas import DeckCardIn


def parse(xml_text: str) -> list[DeckCardIn]:
    root = ET.fromstring(xml_text)
    results: list[DeckCardIn] = []
    for el in root.findall("Cards"):
        name = el.get("Name", "").strip()
        if not name:
            continue
        qty = int(el.get("Quantity", "1") or "1")
        is_sideboard = (el.get("Sideboard", "false") or "false").lower() == "true"
        results.append(DeckCardIn(card_name=name, quantity=qty, board="side" if is_sideboard else "main"))
    return results


def export_dek(cards: list[DeckCardIn]) -> str:
    """Commander decks have no first-class representation in .dek; the
    commander is exported as a normal maindeck card, which is the closest
    MTGO-compatible approximation."""
    root = ET.Element("Deck")
    ET.SubElement(root, "NetDeckID").text = "0"
    ET.SubElement(root, "PreconstructedDeckID").text = "0"
    for c in cards:
        if c.board == "maybe":
            continue
        sideboard = "true" if c.board == "side" else "false"
        ET.SubElement(
            root,
            "Cards",
            CatID="0",
            Quantity=str(c.quantity),
            Sideboard=sideboard,
            Name=c.card_name,
            Annotation="0",
        )
    rough = ET.tostring(root, encoding="utf-8")
    pretty = minidom.parseString(rough).toprettyxml(indent="  ", encoding="utf-8")
    return pretty.decode("utf-8")
