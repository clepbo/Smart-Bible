"""Data output for vision mixers (vMix, OBS, ...): the live verse as XML (and,
from the UI, a PNG of the slide) written to a folder on every change.

``data.xml`` looks like::

    <SmartBible>
      <Slide live="true">
        <Reference>John 3:16</Reference>
        <Version>KJV</Version>
        <Label>John 3:16 (KJV)</Label>
        <Text>For God so loved the world...</Text>
        <Version2>BSB</Version2> <Text2>...</Text2>   (parallel versions)
        <Image>C:\\...\\image.png</Image>
      </Slide>
    </SmartBible>

vMix can read it as an XML data source; OBS can read ``reference.txt`` and
``text.txt`` with a text source set to "read from file".
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from .bible import plain
from .presenter import Slide


def _write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def slide_xml(slide: Slide | None, image_path: Path | None = None) -> bytes:
    root = ET.Element("SmartBible")
    el = ET.SubElement(root, "Slide", live="true" if slide else "false")
    ET.SubElement(el, "Reference").text = slide.reference_text if slide else ""
    parts = slide.parts if slide else ()
    if not parts:
        ET.SubElement(el, "Version").text = ""
        ET.SubElement(el, "Label").text = ""
        ET.SubElement(el, "Text").text = ""
    for i, part in enumerate(parts):
        n = "" if i == 0 else str(i + 1)
        ET.SubElement(el, f"Version{n}").text = part.version
        ET.SubElement(el, f"Label{n}").text = part.label
        ET.SubElement(el, f"Text{n}").text = plain(part.page_text or part.text)
    ET.SubElement(el, "Image").text = str(image_path) if image_path and slide else ""
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def write_text_files(folder: Path, slide: Slide | None, image_path: Path | None = None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    _write(folder / "data.xml", slide_xml(slide, image_path))
    label = slide.parts[0].label if slide and slide.parts else ""
    text = plain(slide.parts[0].page_text or slide.parts[0].text) if slide and slide.parts else ""
    _write(folder / "reference.txt", label.encode("utf-8"))
    _write(folder / "text.txt", text.encode("utf-8"))
