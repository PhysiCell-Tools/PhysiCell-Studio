#!/usr/bin/env python3
"""Parse/serialize round trips for <intracellular type="roadrunner"> maps (current and legacy syntax)."""

import sys
import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1] / "bin"))

PYQT_AVAILABLE = importlib.util.find_spec("PyQt5") is not None
pytestmark = pytest.mark.skipif(not PYQT_AVAILABLE, reason="PyQt5 is required to import sbml_intra")

if PYQT_AVAILABLE:
    import sbml_intra
    from sbml_intra import SBML_ODEs, parse_sbml_maps, sbml_map_problems


NEW_XML = """
<intracellular type="roadrunner">
    <sbml_filename>./config/Toy_Metabolic_Model.xml</sbml_filename>
    <intracellular_dt>0.1</intracellular_dt>
    <map type="io" physicell_name="intracellular oxygen" sbml_species="Oxygen"></map >
    <map type="output" physicell_name="apoptosis" sbml_species="apoptosis_rate"></map>
    <map type="input" physicell_name="vtsc" sbml_species="Volume"></map>
    <map type="output" physicell_name="custom:intra_energy" sbml_species="Energy"></map>
</intracellular>
"""

LEGACY_XML = """
<intracellular type="roadrunner">
    <sbml_filename>./config/Toy_Metabolic_Model.xml</sbml_filename>
    <intracellular_dt>0.01</intracellular_dt>
    <map PC_substrate="oxygen" sbml_species="Oxygen"></map >
    <map PC_phenotype="da" sbml_species="apoptosis_rate"></map>
    <map PC_custom_data="intra_energy" sbml_species="Energy"></map>
</intracellular>
"""


class FakeCellDefTab:
    def __init__(self, intracellular):
        self.current_cell_def = "default"
        self.param_d = {"default": {"intracellular": intracellular}}


def parse(xml):
    elm = ET.fromstring(xml)
    sbml_maps, num_legacy = parse_sbml_maps(elm)
    intracellular = {
        "type": "roadrunner",
        "sbml_filename": elm.find("sbml_filename").text,
        "intracellular_dt": elm.find("intracellular_dt").text if elm.find("intracellular_dt") is not None else None,
        "sbml_maps": sbml_maps,
    }
    return intracellular, num_legacy


def write(intracellular, monkeypatch):
    warnings = []
    monkeypatch.setattr(sbml_intra, "show_studio_warning_window", lambda msg: warnings.append(msg))
    ode = SBML_ODEs.__new__(SBML_ODEs)  # skip building widgets; fill_xml only reads param_d
    ode.celldef_tab = FakeCellDefTab(intracellular)
    pheno = ET.Element("phenotype")
    ode.fill_xml(pheno, "default")
    return pheno.find("intracellular"), warnings


def maps_of(elm):
    return [dict(m.attrib) for m in elm.findall("map")]


def test_new_syntax_round_trip(monkeypatch):
    intracellular, num_legacy = parse(NEW_XML)
    assert num_legacy == 0
    out, warnings = write(intracellular, monkeypatch)
    assert warnings == []
    original = ET.fromstring(NEW_XML)
    assert out.attrib == original.attrib
    assert out.find("sbml_filename").text == original.find("sbml_filename").text
    assert out.find("intracellular_dt").text == original.find("intracellular_dt").text
    assert maps_of(out) == maps_of(original)
    assert [list(m.attrib) for m in out.findall("map")] == [["type", "physicell_name", "sbml_species"]] * 4


def test_legacy_syntax_converts_without_assuming_direction(monkeypatch):
    intracellular, num_legacy = parse(LEGACY_XML)
    assert num_legacy == 3
    assert intracellular["sbml_maps"] == [
        {"type": "", "physicell_name": "intracellular oxygen", "sbml_species": "Oxygen"},
        {"type": "", "physicell_name": "da", "sbml_species": "apoptosis_rate"},
        {"type": "", "physicell_name": "custom:intra_energy", "sbml_species": "Energy"},
    ]
    out, warnings = write(intracellular, monkeypatch)
    # written in the new syntax only; type is left off (PhysiCell will say it is required) and the user is warned
    assert maps_of(out) == [{k: v for k, v in m.items() if k != "type"} for m in intracellular["sbml_maps"]]
    assert not any(k.startswith("PC_") for m in out.findall("map") for k in m.attrib)
    assert len(warnings) == 1 and "has no type" in warnings[0]


def test_legacy_then_typed_saves_cleanly(monkeypatch):
    intracellular, _ = parse(LEGACY_XML)
    for sbml_map, map_type in zip(intracellular["sbml_maps"], ["io", "output", "output"]):
        sbml_map["type"] = map_type
    out, warnings = write(intracellular, monkeypatch)
    assert warnings == []
    assert maps_of(out)[0] == {"type": "io", "physicell_name": "intracellular oxygen", "sbml_species": "Oxygen"}


def test_missing_intracellular_dt_is_omitted(monkeypatch):
    intracellular, _ = parse(NEW_XML)
    intracellular["intracellular_dt"] = None
    out, warnings = write(intracellular, monkeypatch)
    assert out is not None and out.find("intracellular_dt") is None
    assert warnings == []


def test_uniqueness_rules():
    maps = [
        {"type": "io", "physicell_name": "intracellular oxygen", "sbml_species": "Oxygen"},
        {"type": "input", "physicell_name": "oxygen", "sbml_species": "Oxygen"},          # duplicate input species
        {"type": "output", "physicell_name": "intracellular oxygen", "sbml_species": "O2"},  # duplicate output name
        {"type": "output", "physicell_name": "apoptosis", "sbml_species": "Oxygen"},      # fine: outputs may share species
    ]
    problems = sbml_map_problems(maps)
    assert len(problems) == 2
    assert any("sbml_species 'Oxygen'" in p for p in problems)
    assert any("physicell_name 'intracellular oxygen'" in p for p in problems)
