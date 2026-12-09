"""
sbml_intra.py - parameters for the Cell Types -> Intracellular -> ODEs tab

Authors:
Randy Heiland (heiland@iu.edu)
Dr. Paul Macklin (macklinp@iu.edu)
- also rf. Credits.md
"""

import sys
import os
import csv
# import logging

import xml.etree.ElementTree as ET  # https://docs.python.org/2/library/xml.etree.elementtree.html
from pathlib import Path
from PyQt5 import QtCore, QtGui
from PyQt5.QtWidgets import QFrame,QApplication,QWidget,QTabWidget,QLineEdit, QGroupBox,QHBoxLayout,QVBoxLayout,QRadioButton,QLabel,QCheckBox,QComboBox,QScrollArea,QGridLayout,QPushButton,QFileDialog,QTableWidget,QTableWidgetItem,QHeaderView
from studio_classes import QLabelSeparator, QLineEdit_custom

from PyQt5.QtWidgets import QMessageBox, QCompleter, QSizePolicy
from PyQt5.QtCore import QSortFilterProxyModel, Qt, QRect
from PyQt5.QtGui import QStandardItem, QStandardItemModel, QFont
from PyQt5.QtGui import QPixmap
from PyQt5 import QtWidgets

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
import numpy as np

# from multivariate_rules import Window_plot_rules
from studio_classes import ExtendedCombo
from studio_functions import show_studio_warning_window
from xml_constants import *

# Overloading the QLineEdit widget to let us map it to its variable name. Ugh.
class MyQLineEdit(QLineEdit):
    vname = None
    wrow = 0
    wcol = 0
    prev = None

#----------------------------------------------------------------------
# PhysiCell <-> SBML mappings for <intracellular type="roadrunner">
#
# Studio-internal representation (param_d[cdef]["intracellular"]["sbml_maps"]) is a list of dicts:
#     {"type": "io" | "input" | "output" | "", "physicell_name": str, "sbml_species": str}
# An empty "type" means the direction is unknown (e.g., converted from the legacy syntax) and
# must be chosen by the user before PhysiCell will accept the config.
#
# Current syntax (PhysiCell >= MathCancer/PhysiCell#362):
#     <map type="io" physicell_name="intracellular oxygen" sbml_species="Oxygen"/>
# Legacy syntax (read only; converted on parse, never written):
#     <map PC_substrate="oxygen" sbml_species="Oxygen"/>        -> physicell_name="intracellular oxygen"
#     <map PC_custom_data="energy" sbml_species="Energy"/>      -> physicell_name="custom:energy"
#     <map PC_phenotype="da" sbml_species="apoptosis_rate"/>    -> physicell_name="da" (tokens are still accepted)
# The legacy syntax did not automatically pass values between PhysiCell and SBML (that was left to custom
# code), so no direction is assumed for converted maps.

SBML_MAP_TYPES = ["io", "input", "output"]
SBML_PHENOTYPE_TOKENS = ["mms", "mpt", "mmb", "da", "dn", "vtsc", "vtsn", "vff"]  # plus sur_*, ssr_*, ssd_*, ser_*, ctr_*_*

def sbml_map_from_xml_attrib(attrib):
    """Convert the attributes of a <map> element (current or legacy syntax) to the Studio-internal dict.

    Returns (sbml_map, is_legacy)."""
    map_type = attrib.get("type", "").strip().lower()
    if map_type not in SBML_MAP_TYPES:
        if map_type != "":
            print(f"sbml_intra.py: WARNING: unrecognized SBML map type '{attrib.get('type')}'; expected one of {SBML_MAP_TYPES}. Leaving it unset.")
        map_type = ""
    sbml_species = attrib.get("sbml_species", "")

    if "physicell_name" in attrib:
        return {"type": map_type, "physicell_name": attrib["physicell_name"], "sbml_species": sbml_species}, False

    if "PC_substrate" in attrib:
        physicell_name = "intracellular " + attrib["PC_substrate"]
    elif "PC_custom_data" in attrib:
        physicell_name = "custom:" + attrib["PC_custom_data"]
    elif "PC_phenotype" in attrib:
        physicell_name = attrib["PC_phenotype"]
    else:
        physicell_name = ""
    return {"type": map_type, "physicell_name": physicell_name, "sbml_species": sbml_species}, True

def sbml_map_to_xml_attrib(sbml_map):
    """Attributes (in write order) for a <map> element in the current syntax. An unset type is omitted."""
    attrib = {}
    if sbml_map.get("type", "") != "":
        attrib["type"] = sbml_map["type"]
    attrib["physicell_name"] = sbml_map.get("physicell_name", "")
    attrib["sbml_species"] = sbml_map.get("sbml_species", "")
    return attrib

def parse_sbml_maps(intracellular_elm):
    """Parse all <map> children of an <intracellular type="roadrunner"> element.

    Returns (sbml_maps, num_legacy)."""
    sbml_maps = []
    num_legacy = 0
    for map_elm in intracellular_elm.findall("map"):
        sbml_map, is_legacy = sbml_map_from_xml_attrib(map_elm.attrib)
        sbml_maps.append(sbml_map)
        num_legacy += is_legacy
    return sbml_maps, num_legacy

def sbml_map_problems(sbml_maps):
    """Return a list of human-readable problems PhysiCell would reject (empty if the maps are valid)."""
    problems = []
    for idx, sbml_map in enumerate(sbml_maps):
        label = f"map {idx+1} ({sbml_map.get('physicell_name','')} <-> {sbml_map.get('sbml_species','')})"
        if sbml_map.get("type", "") not in SBML_MAP_TYPES:
            problems.append(f"{label} has no type; choose io, input, or output")
        if sbml_map.get("physicell_name", "") == "":
            problems.append(f"{label} has no PhysiCell name")
        if sbml_map.get("sbml_species", "") == "":
            problems.append(f"{label} has no SBML species")

    # PhysiCell requires: unique sbml_species among input maps, unique physicell_name among output maps
    for direction, key in [("input", "sbml_species"), ("output", "physicell_name")]:
        seen = set()
        for sbml_map in sbml_maps:
            if sbml_map.get("type", "") in [direction, "io"]:
                value = sbml_map.get(key, "")
                if value == "":
                    continue
                if value in seen:
                    problems.append(f"{key} '{value}' is set by more than one {direction} map")
                seen.add(value)
    return problems

#----------------------------------------------------------------------
class SBML_ODEs(QWidget):
    def __init__(self, nanohub_flag, microenv_tab, celldef_tab):
        super().__init__()

        # print("\n---------- creating SBML_ODEs(QWidget)")
        self.nanohub_flag = nanohub_flag
        self.homedir = '.'  # reset in studio.py
        self.absolute_data_dir = None   # updated in studio.py

        self.microenv_tab = microenv_tab
        self.celldef_tab = celldef_tab

        self.celltype_name = None

        self.sbml_filename = ""
        # self.intracellular_dt = ""

        self.signal = None
        self.behavior = None
        self.scale_base_for_max = 10.0
        self.scale_base_for_min = 0.1

        self.max_map_table_rows = 50

        self.update_maps_for_custom_data = True

        # table columns' indices
        icol = 0
        self.maps_type_idx = icol
        icol += 1
        self.maps_physicell_name_idx = icol
        icol += 1
        self.maps_species_idx = icol
        icol += 1

        self.num_cols = icol
        self.filling_gui = False  # True while populating widgets from param_d; suppresses write-back

        self.num_maps = 0

        # self.studio_flag = studio_flag
        self.studio_flag = None
        self.vis_tab = None

        self.xml_root = None

        # self.tab = QWidget()
        # self.tabs.resize(200,5)
        
        #-------------------------------------------
        label_width = 110
        value_width = 60
        label_height = 20
        units_width = 170

        self.scroll = QScrollArea()  # might contain centralWidget

        self.sbml_params = QWidget()

        # self.sbml_tab_layout = QGridLayout()
        self.sbml_tab_layout = QVBoxLayout()

        self.substrates = []
        self.signal_l = []
        self.response_l = []

        idx_row = 0
        hlayout = QHBoxLayout()

        self.ode_sbml_frame = QFrame()

        #----------------------------
        # insanity.
        # myhints = QLabel()
        # pixmap = QPixmap("images/sbml_phenotype_hints.png")
        # pixmap = QPixmap("./images/foo.jpg")
        # pixmap = QPixmap(":/images/foo.jpg")
        # myhints.setPixmap(pixmap)
        # myhints.resize(pixmap.width(), pixmap.height())
        # self.sbml_tab_layout.addWidget(myhints)

        s = "Each row maps a PhysiCell value to an SBML species (requires PhysiCell with MathCancer/PhysiCell#362).\n \
  type) input: PhysiCell -> SBML before each intracellular update;\n \
            output: SBML -> PhysiCell after each update; io: both.\n \
  PhysiCell name) any signal or behavior, e.g., 'intracellular oxygen', 'apoptosis',\n \
            'custom:energy'; legacy tokens (vtsc, vtsn, vff, mms, da, ssr_lactate, ...) are also accepted.\n \
            Only 'intracellular <substrate>', 'volume', 'damage', behaviors, custom data, and tokens can be outputs.\n \
  SBML species) a species in your SBML file.\n \
Rules: SBML species must be unique among input/io maps; PhysiCell names must be unique among output/io maps.\n \
Maps read from the legacy syntax (PC_substrate, PC_phenotype, PC_custom_data) have no type: choose one before running.\n \
(SCROLL DOWN to see the table of mappings)"

        explain_syntax = QLabel(s)
        self.sbml_tab_layout.addWidget(explain_syntax)


        ly = QVBoxLayout()
        # self.physiboss_boolean_frame.setLayout(ly)

        hbox = QHBoxLayout()
        label = QLabel("SBML file")
        hbox.addWidget(label)

        self.sbml_file = QLineEdit_custom()
        # self.sbml_file.setFixedWidth(250)
        self.sbml_file.setMinimumWidth(250)
        self.sbml_file.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)  # ??
        self.sbml_file.textChanged.connect(self.sbml_filename_changed)
        hbox.addWidget(self.sbml_file)

        sbml_button = QPushButton("Choose SBML file")
        sbml_button.setStyleSheet("background-color: lightgreen;")
        sbml_button.setFixedWidth(120)
        sbml_button.clicked.connect(self.choose_sbml_file)

        hbox.addWidget(sbml_button)
        hbox.addStretch(1)  # not sure about this, but keeps buttons shoved to left
        ly.addLayout(hbox)

        hbox = QHBoxLayout()
        label = QLabel("Intracellular dt")
        hbox.addWidget(label)

        # self.dt_w = QLineEdit()
        self.dt_w = QLineEdit_custom()
        self.dt_w.setFixedWidth(70)
        self.dt_w.setValidator(QtGui.QDoubleValidator(bottom=1.e-6))
        self.dt_w.textChanged.connect(self.intracellular_dt_changed)
        hbox.addWidget(self.dt_w)
        hbox.addStretch(1)  # not sure about this, but keeps buttons shoved to left
        ly.addLayout(hbox)

        self.sbml_tab_layout.addLayout(ly)

        #------------------------------
        # hbox = QHBoxLayout()
        # ode_label = QLabel("ODEs via SBML in preparation...")
        # ode_label.setFont(QFont('Arial', 30))
        # hbox.addWidget(ode_label)
        # vbox.addLayout(hbox)
        # self.sbml_tab_layout.addWidget(ode_label) 

        self.sbml_tab_layout.addWidget(self.ode_sbml_frame)
        # self.sbml_tab_layout.addStretch()


        #==================================================================
        # self.maps_params.setLayout(self.maps_tab_layout)

        # self.scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
        # self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
        # self.scroll.setWidgetResizable(True)

        # self.scroll.setWidget(self.maps_params) 

        # self.layout = QVBoxLayout(self)  # leave this!
        # self.layout.addWidget(self.scroll)

        #---------------------------------------------------------
        # print("\n---------- calling create_mapping_table")
        mapping_table_vbox = self.create_mapping_table()
        # print("\n---------- back from create_mapping_table")
        self.sbml_tab_layout.addLayout(mapping_table_vbox) 
        # print("\n---------- at 1")
        # self.ode_sbml_frame.setLayout(self.sbml_tab_layout)
        # print("\n---------- at 2")
        #---------
        # self.insert_hacky_blank_lines(self.sbml_tab_layout)


        #==================================================================
        self.sbml_params.setLayout(self.sbml_tab_layout)
        # print("\n---------- at 3")

        self.scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
        self.scroll.setWidgetResizable(True)
        # print("\n---------- at 4")

        self.scroll.setWidget(self.sbml_params) 
        # print("\n---------- at 5")

        self.layout = QVBoxLayout(self)  # leave this!
        # print("\n---------- at 6")
        self.layout.addWidget(self.scroll)
        # print("\n---------- end of SBML_ODEs")


    #--------------------------------------------------------
    def current_intracellular(self):
        # the roadrunner intracellular dict of the cell type shown in the GUI, or None
        if self.filling_gui or self.celldef_tab is None:
            return None
        cdef = self.celldef_tab.current_cell_def
        if cdef is None or cdef not in self.celldef_tab.param_d:
            return None
        intracellular = self.celldef_tab.param_d[cdef].get("intracellular")
        if not intracellular or intracellular.get("type") != "roadrunner":
            return None
        return intracellular

    def sbml_filename_changed(self, text):
        self.sbml_filename = text
        intracellular = self.current_intracellular()
        if intracellular is not None:
            intracellular["sbml_filename"] = text

    def intracellular_dt_changed(self, text):
        intracellular = self.current_intracellular()
        if intracellular is not None:
            intracellular["intracellular_dt"] = text
        # print(self.celldef_tab.param_d[self.celldef_tab.current_cell_def]["intracellular"])
        # self.celldef_tab.param_d[self.celldef_tab.current_cell_def]["intracellular"]["sbml_filename"] = text
        # print(self.celldef_tab.param_d[self.celldef_tab.current_cell_def]["intracellular"])
        # if self.celldef_tab.param_d[self.celldef_tab.current_cell_def]["intracellular"] is not None:
        #     self.celldef_tab.param_d[self.celldef_tab.current_cell_def]["intracellular"]['sbml_filename'] = text
        #     print("sbml_filename_changed: self.celldef_tab.current_cell_def= ",self.celldef_tab.current_cell_def)
            # self.physiboss_update_list_nodes()

    #--------------------------------------------------------
    def create_mapping_table(self):
        vlayout = QVBoxLayout()
        self.maps_table = QTableWidget()

        self.maps_table.setColumnCount(self.num_cols)
        self.maps_table.setRowCount(0)
        self.maps_table.setMinimumHeight(400)
        self.maps_table.setHorizontalHeaderLabels(['type','PhysiCell name','SBML species'])
        header = self.maps_table.horizontalHeader()
        header.setSectionResizeMode(self.maps_physicell_name_idx, QHeaderView.Stretch)
        header.setSectionResizeMode(self.maps_species_idx, QHeaderView.Stretch)

        self.ensure_map_table_rows(self.max_map_table_rows)

        vlayout.addWidget(self.maps_table)
        return vlayout

    #--------------------------------------------------------
    def ensure_map_table_rows(self, nrows):
        # append empty rows (with their widgets) until the table has at least nrows
        for irow in range(self.maps_table.rowCount(), nrows):
            self.maps_table.insertRow(irow)

            w_type = QComboBox()
            w_type.addItems([""] + SBML_MAP_TYPES)
            w_type.currentIndexChanged.connect(self.map_table_changed)
            self.maps_table.setCellWidget(irow, self.maps_type_idx, w_type)

            for icol in [self.maps_physicell_name_idx, self.maps_species_idx]:
                w_me = MyQLineEdit()
                w_me.setFrame(False)
                w_me.vname = w_me
                w_me.wrow = irow
                w_me.wcol = icol
                w_me.textChanged.connect(self.map_table_changed)
                self.maps_table.setCellWidget(irow, icol, w_me)

    #--------------------------------------------------------
    def map_table_changed(self, *args):
        # keep param_d in sync with the table for the cell type shown in the GUI
        intracellular = self.current_intracellular()
        if intracellular is not None:
            intracellular["sbml_maps"] = self.read_map_table()

        #--------------------------------------------------------
    def sizeHint(self):
        return QtCore.QSize(550,650)   # 650

        #--------------------------------------------------------
    def insert_hacky_blank_lines(self, layout):
        idx_row = 4
        for idx in range(11):  # rwh: hack solution to align rows
            blank_line = QLabel("")
            idx_row += 1
            # glayout.addWidget(blank_line, idx_row,0, 1,1) # w, row, column, rowspan, colspan
            layout.addWidget(blank_line) # w, row, column, rowspan, colspan

    #-----------------------------------------------------------
    def choose_sbml_file(self):
        file , check = QFileDialog.getOpenFileName(None, "Please select a SBML file",
                                               "", "SBML Files (*.xml)")
        if check:
            self.sbml_file.setText(os.path.relpath(file, os.getcwd()))

    #-----------------------------------------------------------
    def clear_map(self):
        for irow in range(self.maps_table.rowCount()):
            self.maps_table.cellWidget(irow, self.maps_type_idx).setCurrentIndex(0)
            self.maps_table.cellWidget(irow, self.maps_physicell_name_idx).setText('')
            self.maps_table.cellWidget(irow, self.maps_species_idx).setText('')
        self.num_maps = 0

    #-----------------------------------------------------------
    # fill the PhysiCell-SBML mappings table from param_d[cdef]["intracellular"]["sbml_maps"]
    def fill_map(self, cdef=None):
        if cdef is None:
            cdef = self.celldef_tab.current_cell_def
        intracellular = self.celldef_tab.param_d[cdef]["intracellular"]
        if "sbml_maps" not in intracellular.keys():
            intracellular["sbml_maps"] = []
        sbml_maps = intracellular["sbml_maps"]

        filling_gui = self.filling_gui
        self.filling_gui = True
        try:
            self.clear_map()
            self.ensure_map_table_rows(len(sbml_maps) + 10)
            for irow, sbml_map in enumerate(sbml_maps):
                map_type = sbml_map.get("type", "")
                type_idx = SBML_MAP_TYPES.index(map_type) + 1 if map_type in SBML_MAP_TYPES else 0
                self.maps_table.cellWidget(irow, self.maps_type_idx).setCurrentIndex(type_idx)
                self.maps_table.cellWidget(irow, self.maps_physicell_name_idx).setText(sbml_map.get("physicell_name", ""))
                self.maps_table.cellWidget(irow, self.maps_species_idx).setText(sbml_map.get("sbml_species", ""))
            self.num_maps = len(sbml_maps)
        finally:
            self.filling_gui = filling_gui

    #-----------------------------------------------------------
    # Read the mappings currently in the table (rows with neither a PhysiCell name nor an SBML species are skipped)
    def read_map_table(self):
        sbml_maps = []
        for irow in range(self.maps_table.rowCount()):
            map_type = self.maps_table.cellWidget(irow, self.maps_type_idx).currentText()
            physicell_name = self.maps_table.cellWidget(irow, self.maps_physicell_name_idx).text().strip()
            species = self.maps_table.cellWidget(irow, self.maps_species_idx).text().strip()
            if physicell_name or species:
                sbml_maps.append({"type": map_type, "physicell_name": physicell_name, "sbml_species": species})
        self.num_maps = len(sbml_maps)
        return sbml_maps

    #-----------------------------------------------------------
    def valid_signal(self, signal):
        if signal in self.signal_l:
            return True
        else:
            return False
    #-----------------------------------------------------------
    def valid_behavior(self, behavior):
        if behavior in self.response_l:
            return True
        else:
            return False

    #-----------------------------------------------------------
    def check_for_duplicate(self, cell_type_new,signal_new,behavior_new,direction_new):
        print("check_for_duplicate(): num_maps=",self.num_maps)
        # for irow in range(self.max_map_table_rows):
        for irow in range(self.num_maps):
        # self.maps_celltype_idx = 0
        # self.maps_response_idx = 1
        # self.maps_minval_idx = 2
        # self.maps_baseval_idx = 3
        # self.maps_maxval_idx = 4
        # self.maps_signal_idx = 5
        # self.maps_direction_idx = 6
        # self.maps_halfmax_idx = 7
        # self.maps_hillpower_idx = 8
        # self.maps_applydead_idx = 9
            cell_type = self.maps_table.cellWidget(irow, self.maps_celltype_idx).text()
            # if cell_type == '':
                # break
            if cell_type == cell_type_new:
                signal = self.maps_table.cellWidget(irow, self.maps_signal_idx).text()
                if signal == signal_new:
                    behavior = self.maps_table.cellWidget(irow, self.maps_response_idx).text()
                    if behavior == behavior_new:
                        direction = self.maps_table.cellWidget(irow, self.maps_direction_idx).text()
                        if direction == direction_new:
                            return irow

        return -1

    #--------------------------------------------------------
    # Delete an entire map. 
    def delete_map_cb(self):
        row = self.maps_table.currentRow()
        # print(f'------------- delete_map_cb(), row={row}, self.num_maps={self.num_maps}')
        # if row < 0:
        if (row < 0) or (row+1 > self.num_maps) or (self.num_maps <= 0):
            msg = f'Error: Select a row with a map before deleting.'
            show_studio_warning_window(msg)
            return
        for irow in range(row, self.max_map_table_rows):
            try:
                self.maps_table.cellWidget(irow,self.maps_celltype_idx).wrow -= 1  # sufficient to only decr the "name" column
            except:
                msg = f'Warning: could not decrement row {irow} from the Maps table. Select a row before deleting.'
                show_studio_warning_window(msg)
                return

        self.maps_table.removeRow(row)
        self.add_row_maps_table(self.max_map_table_rows - 1)
        self.num_maps -= 1

    #-----------------------------------------------------------
    def validate_maps_cb(self):
        return

    #-----------------------------------------------------------
    def clear_comboboxes(self):
        # self.substrates.clear()
        self.signal_l.clear()
        self.response_l.clear()

        self.celltype_combobox.clear()
        self.signal_combobox.clear()
        self.response_combobox.clear()

    #-----------------------------------------------------------
    def fill_signals_widget(self):
        # print("\n maps_tab:-------------------fill_signals_widget()")
        self.signal_l.clear()
        self.signal_combobox.clear()

        self.signal_l = self.create_signal_list()

        self.signal_combobox.addItems(self.signal_l)

        self.signal_combobox.setCurrentIndex(0)

    def create_signal_list(self):
        signal_l = []
        for s in self.substrates:
            signal_l.append(s)
        for s in self.substrates:
            signal_l.append("intracellular " + s)
        for s in self.substrates:
            signal_l.append(s + " gradient")

        signal_l += ["pressure","volume"]

        # print("       self.celldef_tab.param_d.keys()= ",self.celldef_tab.param_d.keys())
        for ct in self.celldef_tab.param_d.keys():
            signal_l.append("contact with " + ct)

        # special
        signal_l += ["contact with live cell","contact with dead cell","contact with BM","damage","dead","attacking","total attack time","damage delivered","time","apoptotic","necrotic"]

        # append all custom data (but *only* for a single cell_def!)
        cell_def0 = list(self.celldef_tab.param_d.keys())[0]
        for custom_var in list(self.celldef_tab.param_d[cell_def0]['custom_data'].keys()):
            signal_name = "custom:" + custom_var
            signal_l.append(signal_name)

        return signal_l

    #-----------------------------------------------------------
    def fill_responses_widget(self):
        self.response_l.clear()
        self.response_combobox.clear()

        self.response_l = self.create_response_list()
        #---- finally, use the self.response_l list to create the combobox entries
        #     self.response_model.setItem(idx, 0, item)
        self.response_combobox.addItems(self.response_l)

        self.response_combobox.setCurrentIndex(0)
        self.celldef_tab.par_dist_fill_responses_widget(self.response_l + ["Volume"]) # everything else is lowercase, but this can stand out because it's not a true behavior, but rather the unique non-behavior that can be set by ICs

    def create_response_list(self):
        # TODO: figure out how best to organize these responses
        response_l = []
        for s in self.substrates:
            response_l.append(s + " secretion")
        for s in self.substrates:
            response_l.append(s + " secretion target")
        for s in self.substrates:
            response_l.append(s + " uptake")
        for s in self.substrates:
            response_l.append(s + " export")
        response_l.append("cycle entry")
        response_l.append("attack damage rate")
        response_l.append("attack duration")
        response_l.append("damage rate")
        response_l.append("damage repair rate")
        for idx in range(6):  # TODO: hardwired
            response_l.append("exit from cycle phase " + str(idx))

        response_l += ["apoptosis","necrosis","migration speed","migration bias","migration persistence time"]

        for s in self.substrates:
            response_l.append("chemotactic response to " + s)

        response_l += ["cell-cell adhesion", "cell-cell adhesion elastic constant"]

        for ct in self.celldef_tab.param_d.keys():
            response_l.append("adhesive affinity to " + ct)

        # special
        response_l += ["relative maximum adhesion distance","cell-cell repulsion","cell-BM adhesion","cell-BM repulsion","phagocytose apoptotic cell","phagocytose necrotic cell","phagocytose other dead cell"]

        for verb in ["phagocytose ","attack ","fuse to ","transform to ","immunogenicity to "]:  # verb
            for ct in self.celldef_tab.param_d.keys():
                response_l.append(verb + ct)

        # more special
        response_l += ["is_movable","cell attachment rate","cell detachment rate","maximum number of cell attachments"]

        # append all custom data (but *only* for a single cell_def!)
        cell_def0 = list(self.celldef_tab.param_d.keys())[0]
        for custom_var in self.celldef_tab.param_d[cell_def0]['custom_data'].keys():
            response_name = "custom:" + custom_var
            response_l.append(response_name)
        return response_l

    #-----------------------------------------------------------
    def fill_gui(self, cdname):
        intracellular = self.celldef_tab.param_d[cdname]["intracellular"]
        self.filling_gui = True
        try:
            self.sbml_file.setText(intracellular.get("sbml_filename") or "")
            self.dt_w.setText(intracellular.get("intracellular_dt") or "")
            self.fill_map(cdname)
        finally:
            self.filling_gui = False

    #-----------------------------------------------------------
    # Check param_d[cdef]["intracellular"] before writing it. Returns False only if the element cannot be written at all;
    # problems with individual maps are reported but the maps are still written so nothing the user entered is lost.
    def validate_params(self,cdef):
        intracellular = self.celldef_tab.param_d[cdef]["intracellular"]
        if "type" not in intracellular.keys():
            msg = f'Error: Missing "type" in intracellular subtab for ODEs in {cdef}. Please provide before saving the XML.'
            show_studio_warning_window(msg)
            return False

        if not intracellular.get("sbml_filename"):
            msg = f'Error: Missing "SBML file" in intracellular subtab for ODEs in {cdef}. Please provide before saving the XML.'
            show_studio_warning_window(msg)
            return False

        # intracellular_dt is optional (PhysiCell falls back to the global <dt_intracellular>), but must be positive if given
        dt = intracellular.get("intracellular_dt") or ""
        if dt != "":
            try:
                if float(dt) <= 0.0:
                    raise ValueError
            except ValueError:
                msg = f'Error: Invalid "intracellular_dt" ({dt}) in intracellular subtab for ODEs in {cdef}. It must be positive (or empty to use the global intracellular dt).'
                show_studio_warning_window(msg)
                return False

        if "sbml_maps" not in intracellular.keys():
            intracellular["sbml_maps"] = []

        problems = sbml_map_problems(intracellular["sbml_maps"])
        if problems:
            msg = f'Warning: the SBML mappings for {cdef} will be saved, but PhysiCell will reject them until these are fixed:\n  - ' + "\n  - ".join(problems)
            print(msg)
            show_studio_warning_window(msg)

        return True

    #-----------------------------------------------------------
    # Generate the <intracellular type="roadrunner"> XML from param_d[cdef]["intracellular"]
    def fill_xml(self,pheno,cdef):
        # <intracellular type="roadrunner">
        #     <sbml_filename>./config/demo.xml</sbml_filename>
        #     <intracellular_dt>0.01</intracellular_dt>
        #     <map type="io" physicell_name="intracellular oxygen" sbml_species="Oxygen"/>
        #     <map type="output" physicell_name="apoptosis" sbml_species="apoptosis_rate"/>

        if not self.validate_params(cdef):
            print(f"sbml_intra.py: fill_xml(): intracellular params for {cdef} not valid; not writing them to the XML")
            return

        intracellular = self.celldef_tab.param_d[cdef]["intracellular"]

        intracell = ET.SubElement(pheno, "intracellular",{"type":intracellular["type"]})
        intracell.text = indent14  # affects indent of child
        intracell.tail = "\n" + indent12

        elm = ET.SubElement(intracell, "sbml_filename")
        elm.text = intracellular["sbml_filename"]
        elm.tail = indent14

        if intracellular.get("intracellular_dt"):
            elm = ET.SubElement(intracell, "intracellular_dt")
            elm.text = intracellular["intracellular_dt"]
            elm.tail = indent14

        for sbml_map in intracellular["sbml_maps"]:
            elm = ET.SubElement(intracell, "map", sbml_map_to_xml_attrib(sbml_map))
            elm.text = ""
            elm.tail = indent14

        elm.tail = indent12  # last child closes the <intracellular> element
        return
