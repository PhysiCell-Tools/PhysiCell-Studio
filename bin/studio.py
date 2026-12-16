"""
studio.py - driving module for the PhysiCell Studio to read in a PhysiCell config file (.xml), easily edit (e.g., change parameter values, add/delete more "objects", including substrates and cell types), and save the updated config file. In addition to tabs related to the XML, we provide additional tabs for creating initial conditions (ICs) for cells (in .csv format), running a simulation, and visualizing output.

Authors:
Randy Heiland (heiland@iu.edu): lead designer and developer
Dr. Vincent Noel, Institut Curie: Cell Types|Intracellular|boolean, etc.
Dr. Marco Ruscone, Institut Curie: Cell Types|Intracellular|boolean, etc.
Dr. Daniel Bergman, University of Maryland, Baltimore: ICs bioinformatics, etc.
Dr. Heber Rocha, Indiana University: cell type filters, movies, etc.
Dr. Paul Macklin (macklinp@iu.edu): PI, funding, designing, and testing

Macklin Lab members (grads & postdocs): testing, design, code contributions.
Many IU undergraduate students affiliated with the Macklin Lab: testing, design, code contributions.
PhysiCell community: testing, design, code contributions.
Rf. Credits.md

"""

import os
import platform
import sys
import time
import argparse
import logging
import traceback
import shutil # for possible copy of file
import zipfile
import glob
import urllib.request
from pathlib import Path
import xml.etree.ElementTree as ET  # https://docs.python.org/2/library/xml.etree.elementtree.html
# from xml.dom import minidom   # possibly explore later if we want to access/update *everything* in the DOM
import numpy as np

from PyQt5 import QtCore, QtGui
from PyQt5.QtWidgets import *
from PyQt5.QtGui import QPalette, QColor, QIcon, QFont
from PyQt5.QtCore import Qt, QLocale
from PyQt5.QtWidgets import QStyleFactory

from validate_xml_accessory_files import validate_xml_accessory_files
from pretty_print_xml import pretty_print
from config_tab import Config
from cell_def_tab import CellDef, CellDefException
from microenv_tab import SubstrateDef 
from user_params_tab import UserParams 
try:
    from rules_tab import Rules
except:
    pass
from ics_tab import ICs
from populate_tree_cell_defs import populate_tree_cell_defs
from run_tab import RunModel 
from settings import StudioSettings
# from legend_tab import Legend 

from galaxy_functions import save_project_galaxy_ui, load_project_galaxy_history,  \
    save_output_galaxy_ui, \
    get_galaxy_history, download_config_galaxy, download_zipped_csv_galaxy, download_all_zipped_galaxy
from python_shell import open_python_shell
from project_io import ProjectIO
from uq_physicell_db import open_uq_database_cb, open_database_at_startup
try:
    from galaxy_ie_helpers import put, find_matching_history_ids, get
except:
    # print("----- Note: cannot import from galaxy_ie_helpers ")
    pass

try:
    from simulariumio import UnitData, MetaData, DisplayData, DISPLAY_TYPE, ModelMetaData
    from simulariumio.physicell import PhysicellConverter, PhysicellData
    simularium_installed = True
except:
    simularium_installed = False

PHYSIBOSS_MODELS_IMPORTED = False
try:
    import physiboss_models
    import requests
    from github import RateLimitExceededException
except ImportError:
    print("----- Warning: physiboss_models not imported.")
    print("      You can try to run 'pip install -r requirements.txt'")
    print("      PhysiBoSS model loading functionality will be disabled.")
    PHYSIBOSS_MODELS_IMPORTED = False
else:
    PHYSIBOSS_MODELS_IMPORTED = True
    # PyGithub's default retry sleeps until the GitHub API quota resets (up to an hour),
    # which blocks Studio startup. Fail fast instead, and skip the PhysiBoSS-Models menu.
    try:
        from functools import partial
        from github import Github
        import physiboss_models.models
        physiboss_models.models.Github = partial(Github, retry=None, timeout=10)
    except (ImportError, AttributeError):
        pass

def SingleBrowse(self):
    filePath = QFileDialog.getOpenFileName(self,'',".",'*.xml')

def add_menu_separator(menu, color="#888888", thickness=1, v_margin=3, h_margin=8):
    """Add a visible horizontal separator to a QMenu via QWidgetAction."""
    line = QLabel()
    line.setFixedHeight(thickness)
    line.setStyleSheet(f"background-color: {color}; border: none;")
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(h_margin, v_margin, h_margin, v_margin)
    layout.setSpacing(0)
    layout.addWidget(line)
    action = QWidgetAction(menu)
    action.setDefaultWidget(wrapper)
    menu.addAction(action)

def startup_notice():
    msgBox = QMessageBox()
    msgBox.setIcon(QMessageBox.Information)
    msgBox.setText("Editing the template config file from the Studio's /config directory. If you want to edit another, use File->Open or File->Load user project")
    msgBox.setStandardButtons(QMessageBox.Ok)

    returnValue = msgBox.exec()
    # if returnValue == QMessageBox.Ok:
    #     print('OK clicked')

def quit_cb():
    global studio_app
    studio_app.quit()

def xml_has_pkpd_elements(xml_root):
    return xml_root.find(".//PK") is not None or xml_root.find(".//PD") is not None

def pkpd_not_found_notice():
    msgBox = QMessageBox()
    msgBox.setIcon(QMessageBox.Warning)
    msgBox.setTextFormat(Qt.RichText)
    msgBox.setText("The --pkpd flag was passed, but no PhysiPKPD elements (&lt;PK&gt; or &lt;PD&gt;) were found in this config file. "
                    "This may mean PhysiPKPD was not included when your project was compiled. "
                    "Visit <a href=\"https://github.com/drbergman-lab/PhysiPKPD.git\">https://github.com/drbergman-lab/PhysiPKPD.git</a> to add PhysiPKPD to your project.")
    msgBox.setStandardButtons(QMessageBox.Ok)
    msgBox.exec()

def pkpd_flag_missing_notice():
    msgBox = QMessageBox()
    msgBox.setIcon(QMessageBox.Warning)
    msgBox.setTextFormat(Qt.PlainText)
    msgBox.setText("This config file contains PhysiPKPD elements (<PK> and/or <PD>), but Studio was launched without the --pkpd flag. "
                    "You will not be able to view or edit these parameters, and saving from this session will permanently remove them from the file. "
                    "Re-launch with --pkpd to preserve and edit them.")
    msgBox.setStandardButtons(QMessageBox.Ok)
    msgBox.exec()

def confirm_save_without_pkpd():
    msgBox = QMessageBox()
    msgBox.setIcon(QMessageBox.Warning)
    msgBox.setTextFormat(Qt.PlainText)
    msgBox.setText("This config file contains PhysiPKPD elements (<PK> and/or <PD>), but Studio was launched without the --pkpd flag. "
                    "Saving now will permanently remove those elements from the file. "
                    "Cancel and re-launch with --pkpd if you want to keep them.")
    msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
    msgBox.setDefaultButton(QMessageBox.Cancel)
    return msgBox.exec() == QMessageBox.Ok

class PhysiCellXMLCreator(QWidget):
    def __init__(self, config_file, studio_flag, skip_validate_flag, rules_flag, model3D_flag, tensor_flag, exec_file, nanohub_flag, galaxy_flag, is_movable_flag, pytest_flag, biwt_flag, samples_flag, pkpd_flag, uq_flag=False, parent = None):
        super(PhysiCellXMLCreator, self).__init__(parent)
        QLocale.setDefault(QLocale(QLocale.English, QLocale.UnitedStates))
        if model3D_flag:
            try:
                import vtk
            except:
                print("\nError: Unable to `import vtk` for 3D visualization. \nYou can try to do `pip install vtk` from the command line and then and re-run the Studio, or run the Studio without the 3D visualization argument and settle for 2D vis.\n")
                sys.exit(-1)
            from vis3D_tab import Vis 

            # if tensor3D_flag:
            #     try:
            #         if tensor3D_flag:
            #     except:
        else:
            from vis_tab import Vis 

        self.studio_flag = studio_flag 
        # self.view_shading = None
        self.skip_validate_flag = skip_validate_flag 
        self.rules_flag = rules_flag 
        self.model3D_flag = model3D_flag 
        self.tensor_flag = tensor_flag 
        self.nanohub_flag = nanohub_flag 
        self.galaxy_flag = galaxy_flag 
        self.fix_min_size = not self.galaxy_flag
        self.ecm_flag = False 
        self.pytest_flag = pytest_flag 
        self.biwt_flag = biwt_flag
        self.pkpd_flag = pkpd_flag
        self.uq_flag = uq_flag   # --uq: File menu entry to import a UQ-PhysiCell database
        self.samples_flag = samples_flag

        self.rules_tab_index = None

        self.plot_tab_index = 6
        if self.rules_flag:
            self.rules_tab_index = 4
            self.plot_tab_index = 7

        self.title_prefix = "PhysiCell Studio: "

        self.vis2D_gouraud = False

        if( 'HOME' in os.environ.keys() ):
            if "home/nanohub" in os.environ['HOME']:
                self.nanohub_flag = True

        if self.nanohub_flag:
            try:
                tool_dir = os.environ['TOOLPATH']
                dataDirectory = os.path.join(tool_dir,'data')
            except:
                binDirectory = os.path.dirname(os.path.abspath(__file__))
                dataDirectory = os.path.join(binDirectory,'..','data')
                print("-------- dataDirectory (relative) =",dataDirectory)
            self.absolute_data_dir = os.path.abspath(dataDirectory)
            print("-------- absolute_data_dir =",self.absolute_data_dir)

            # NOTE: if your C++ needs to also have an absolute path to data dir, do so via an env var
            # os.environ['KIDNEY_DATA_PATH'] = self.absolute_data_dir

        if PHYSIBOSS_MODELS_IMPORTED:
            self.physiboss_models_flag = True
            try:
                self.p = None # Necessary to download files!
                self.physiboss_models_db = physiboss_models.Database()
                self.physiboss_models_menu = None
                self.physiboss_models_menus = {}
                self.physiboss_models_configs = {}
            except RateLimitExceededException:
                self.physiboss_models_flag = False
                print("----- Warning: GitHub API rate limit exceeded; PhysiBoSS-Models menu disabled for this session.")
            except requests.exceptions.RequestException:
                self.physiboss_models_flag = False
                print("----- Warning: unable to reach GitHub (offline?); PhysiBoSS-Models menu disabled for this session.")
            except Exception as e:
                self.physiboss_models_flag = False
                print(f"----- Warning: unable to create the physiboss_models.Database() ({type(e).__name__}: {e}); PhysiBoSS-Models menu disabled for this session.")

        self.project_io = ProjectIO(self)

        # Menus
        vlayout = QVBoxLayout(self)
        menuWidget = QWidget(self.menu())
        vlayout.addWidget(menuWidget)

        self.setLayout(vlayout)

        self.current_dir = os.getcwd()
        print("self.current_dir = ",self.current_dir)
        logging.debug(f'self.current_dir = {self.current_dir}')

        if config_file:   # user specified config file on command line with "-c" arg
            self.current_xml_file = os.path.join(self.current_dir, config_file)
            print("got config_file=",config_file)
        else:
            self.current_xml_file = os.path.join(self.current_dir, 'config', 'PhysiCell_settings.xml')
            if not Path(self.current_xml_file).is_file():
                print("\n\nError: A default config/PhysiCell_settings.xml does not exist\n and you did not specify a config file using the '-c' argument.\n")
                sys.exit(1)

        retval = validate_xml_accessory_files(self.current_xml_file)
        # print("retval from validate xml accessory files ---> ",retval)
        if len(retval) > 0:
            print(f"\nERROR: {retval}\n")
            sys.exit(-1)


        # NOTE! We operate *directly* on a default .xml file, not a copy.
        self.setWindowTitle(self.title_prefix + self.current_xml_file)
        self.config_file = self.current_xml_file  # to Save
        print(f"studio: (default) self.config_file = {self.config_file}")

        try:
            self.tree = ET.parse(self.config_file)
            # print(f"studio: (default) self.tree = {self.tree}")
        except:
            msgBox = QMessageBox()
            msgBox.setText(f'Error parsing the {self.config_file} Please check it for correctness.')
            msgBox.setStandardButtons(QMessageBox.Ok)
            returnValue = msgBox.exec()
            print(f'\nError parsing the {self.config_file} Please check it for correctness.')
            sys.exit(-1)

        self.xml_root = self.tree.getroot()
        # print(f"studio: (default) self.xml_root = {self.xml_root}")

        if self.pkpd_flag and not xml_has_pkpd_elements(self.xml_root):
            pkpd_not_found_notice()
        elif not self.pkpd_flag and xml_has_pkpd_elements(self.xml_root):
            pkpd_flag_missing_notice()

        self.num_models = 0
        self.model = {}  # key: name, value:[read-only, tree]

        self.config_tab = Config(self)
        self.config_tab_index = 0
        self.config_tab.xml_root = self.xml_root
        self.config_tab.fill_gui()

        # Trying/failing to force the proper display of (default) checkboxes
        self.config_tab.save_svg.update()
        self.config_tab.save_svg.repaint()

        if self.nanohub_flag:  # rwh - test if works on nanoHUB
            print("studio.py: ---- TRUE nanohub_flag: updating config_tab folder")
            # self.config_tab.folder.setText('tmpdir')
            self.config_tab.folder.setText('.')
            self.config_tab.csv_folder.setEnabled(False)

        self.microenv_tab = SubstrateDef(self.config_tab, self.pkpd_flag)
        self.microenv_tab_index = 1
        self.microenv_tab.xml_root = self.xml_root
        substrate_name = self.microenv_tab.first_substrate_name()
        # print("studio.py: first_substrate_name=",substrate_name)
        self.microenv_tab.populate_tree()  # rwh: both fill_gui and populate_tree??


        self.celldef_tab = CellDef(self)
        self.celldef_tab.xml_root = self.xml_root
        if is_movable_flag:
            self.celldef_tab.is_movable_w.setEnabled(True)

        cd_name = self.celldef_tab.first_cell_def_name()
        logging.debug(f'studio.py: first_cell_def_name= {cd_name}')
        self.celldef_tab.config_path = self.current_xml_file


        self.celldef_tab.fill_substrates_comboboxes() # do before populate? Yes, assuming we check for cell_def != None

        # Beware: this may set the substrate chosen for Motility/[Advanced]Chemotaxis
        populate_tree_cell_defs(self.celldef_tab, self.skip_validate_flag, pkpd_flag=self.pkpd_flag)
        # self.celldef_tab.customdata.param_d = self.celldef_tab.param_d


        # print("\n\n---- studio.py: calling celldef_tab.fill_celltypes_comboboxes()")
        self.celldef_tab.fill_celltypes_comboboxes()

        self.microenv_tab.celldef_tab = self.celldef_tab

        self.user_params_tab = UserParams(self)
        self.user_params_tab.xml_root = self.xml_root
        self.user_params_tab.fill_gui()

        #------------------
        self.tabWidget = QTabWidget()
        self.tabWidget.setStyleSheet('''
            QTabWidget::tab-bar {
                alignment: center;
            }
            QTabBar::tab:selected {background: orange;}
        ''')
        self.tabWidget.addTab(self.config_tab,"Config Basics")
        self.tabWidget.addTab(self.microenv_tab,"Microenvironment")
        self.tabWidget.addTab(self.celldef_tab,"Cell Types")
        self.tabWidget.addTab(self.user_params_tab,"User Params")
        self.tabWidget.currentChanged.connect(self.tab_change_cb)

        self.current_dir = os.getcwd()
        # print("studio.py: self.current_dir = ",self.current_dir)
        logging.debug(f'studio.py: self.current_dir = {self.current_dir}')

        if self.rules_flag:
            self.rules_tab = Rules(self)
            self.tabWidget.addTab(self.rules_tab,"Rules")
            self.rules_tab.xml_root = self.xml_root
            self.microenv_tab.rules_tab = self.rules_tab
            self.celldef_tab.rules_tab = self.rules_tab
            if self.nanohub_flag:
                self.rules_tab.absolute_data_dir = self.absolute_data_dir
            self.rules_tab.fill_gui()

            if self.nanohub_flag:
                self.rules_tab.rules_folder.setText(self.absolute_data_dir)

        if self.studio_flag:
            logging.debug(f'studio.py: creating ICs, Run, and Plot tabs')
            self.ics_tab = ICs(self)
            self.config_tab.ics_tab = self.ics_tab
            self.microenv_tab.ics_tab = self.ics_tab
            self.ics_tab.fill_celltype_combobox()
            self.ics_tab.fill_substrate_combobox()
            self.ics_tab.reset_info()

            if self.nanohub_flag:  # rwh - test if works on nanoHUB
                # print("studio.py: ---- TRUE nanohub_flag: updating ics_tab folder")
                # self.ics_tab.csv_folder.setText('')
                self.config_tab.csv_folder.setText(self.absolute_data_dir)
                self.config_tab.csv_folder.setEnabled(False)
                self.config_tab.csv_file.setText("mycells.csv")

                self.ics_tab.csv_folder.setText(self.absolute_data_dir)
                self.ics_tab.output_file.setText("mycells.csv")
                self.ics_tab.csv_folder.setEnabled(False)
            else:
                # print("studio.py: ---- FALSE nanohub_flag: NOT updating ics_tab folder")
                self.ics_tab.fill_gui()  # New Aug 2023

            self.celldef_tab.ics_tab = self.ics_tab
            # self.rules_tab.fill_gui()
            self.tabWidget.addTab(self.ics_tab,"ICs")

            self.run_tab = RunModel(self)

            self.homedir = os.getcwd()
            # print("studio.py: self.homedir = ",self.homedir)
            if self.nanohub_flag:
                try:
                    # cachedir = os.environ['CACHEDIR']
                    toolpath = os.environ['TOOLPATH']
                    print("studio.py: toolpath= ",toolpath)
                    # full_path = os.path.join(toolpath, "data")
                    self.homedir = os.path.join(toolpath, "data")
                except:
                    print("studio.py: exception doing os.environ('TOOLPATH')")

            self.run_tab.homedir = self.homedir

            if not self.nanohub_flag:
                self.run_tab.exec_name.setText(os.path.join(self.homedir, exec_file))
            else:
                # self.run_tab.exec_name.setText(os.path.join(self.homedir, "bin", exec_file))
                self.run_tab.exec_name.setText(os.path.join(exec_file))

            self.run_tab.config_xml_name.setText(self.current_xml_file)

            self.run_tab.config_file = self.current_xml_file
            self.run_tab.config_xml_name.setText(self.current_xml_file)

            self.tabWidget.addTab(self.run_tab,"Run")

            # config_tab needed for 3D domain boundary outline
            self.vis_tab = Vis(self.studio_flag, self.rules_flag, self.nanohub_flag, self.config_tab, self.microenv_tab, self.celldef_tab, self.user_params_tab, self.rules_tab, self.ics_tab, self.run_tab, self.model3D_flag, self.tensor_flag, self.ecm_flag, self.galaxy_flag)
            self.vis_tab.output_folder.setText(self.config_tab.folder.text())
            self.vis_tab.update_output_dir(self.config_tab.folder.text())
            self.config_tab.vis_tab = self.vis_tab
            if self.nanohub_flag:  # rwh - test if works on nanoHUB
                # self.vis_tab.output_folder.setText('tmpdir')
                self.vis_tab.output_folder.setText('.')
                # self.vis_tab.output_folder.setEnabled(False)
                self.vis_tab.output_folder_button.setEnabled(False)

            self.vis_tab.config_tab = self.config_tab
            self.run_tab.vis_tab = self.vis_tab
            self.tabWidget.addTab(self.vis_tab,"Plot")
            self.enablePlotTab(False)
            self.enablePlotTab(True)

            self.studio_settings = StudioSettings(self, self.fix_min_size, self.vis_tab, self.galaxy_flag)  # pass in dict eventually

            self.run_tab.vis_tab = self.vis_tab
            logging.debug(f'studio.py: calling vis_tab.substrates_cbox_changed_cb(2)')
            self.vis_tab.fill_substrates_combobox(self.celldef_tab.substrate_list)
            self.vis_tab.init_plot_range(self.config_tab)

            self.vis_tab.update_output_dir(self.config_tab.folder.text())
            self.vis_tab.reset_model()


        vlayout.addWidget(self.tabWidget)

        self.resize(1100, 790)  # width, height (height >= Cell Types|Death params)
        if self.fix_min_size:
            self.setMinimumSize(1100, 790)  #width, height of window

        if self.model3D_flag:
            self.tabWidget.setCurrentIndex(self.plot_tab_index)
        else:
            self.tabWidget.setCurrentIndex(self.config_tab_index)  # Config (default)


    def tab_change_cb(self,index: int):
        if index == self.microenv_tab_index: # microenv_tab
            self.microenv_tab.update_3D()

        elif self.rules_tab_index and (index == self.rules_tab_index): 
            if self.rules_tab.update_rules_for_custom_data:
                print("studio.py: need to update Rules comboboxes for changed custom data")
                self.rules_tab.fill_signals_widget()
                self.rules_tab.fill_responses_widget()
                self.rules_tab.update_rules_for_custom_data = False
            self.rules_tab.update_base_value()

    def about_pyqt(self):
        msgBox = QMessageBox()
        msgBox.setTextFormat(Qt.RichText)
        about_text = """ 
PhysiCell Studio is developed using PyQt5.<br><br>

For licensing information:<br>
<a href="https://github.com/PyQt5/PyQt/blob/master/LICENSE">github.com/PyQt5/PyQt/blob/master/LICENSE</a>

        """
        msgBox.setText(about_text)
        msgBox.setStandardButtons(QMessageBox.Ok)
        returnValue = msgBox.exec()

    def about_studio(self):
        msgBox = QMessageBox()
        msgBox.setTextFormat(Qt.RichText)
        version_file =  os.path.realpath(os.path.join(os.path.dirname(__file__), '..', 'VERSION.txt'))
        try:
            with open(version_file) as f:
                v = f.readline()
        except:
            v = "(can't find VERSION.txt)\n"
            print("Unable to open ",version_file)
        about_text = "Version " + v + """ <br><br>
PhysiCell Studio is a tool to provide graphical editing of a PhysiCell model and, optionally, run a model and visualize results. &nbsp; It is led by the Macklin Lab (Indiana University) with contributions from the PhysiCell community.<br><br>

NOTE: When loading a model (.xml configuration file), it must be a "flat" format for the  cell_definitions, i.e., all parameters need to be defined. &nbsp; Legacy PhysiCell models used a hierarchical format in which a cell_definition could inherit from a parent. &nbsp; The hierarchical format is not supported in the Studio.<br><br>

For more information:<br>
<a href="https://github.com/PhysiCell-Tools/PhysiCell-Studio">github.com/PhysiCell-Tools/PhysiCell-Studio</a><br>
<a href="https://github.com/rheiland/PhysiCell-Studio/blob/main/user-guide/README.md">Studio User Guide (draft)</a><br>
<a href="https://github.com/MathCancer/PhysiCell">https://github.com/MathCancer/PhysiCell</a><br>
<br>
PhysiCell Studio is provided "AS IS" without warranty of any kind. &nbsp; In no event shall the Authors be liable for any damages whatsoever.<br>
        """
        msgBox.setText(about_text)
        msgBox.setStandardButtons(QMessageBox.Ok)
        # msgBox.buttonClicked.connect(msgButtonClick)

        returnValue = msgBox.exec()

    def settings_studio_cb(self):
        self.studio_settings.hide()
        self.studio_settings.show()

    def enablePlotTab(self, bval):
        # self.tabWidget.setTabEnabled(5, bval)
        self.tabWidget.setTabEnabled(self.plot_tab_index, bval)


    def model_summary_cb(self):
        # print("studio.py: model_summary_cb")
        self.vis_tab.model_summary_cb()

    def filterUI_cb(self):
        # print("studio.py: filterUI_cb")
        self.vis_tab.filterUI_cb()

    def get_galaxy_history_cb(self):
        get_galaxy_history(self)

    def run_model_cb(self):
        # print("studio.py: run_model_cb")
        self.run_tab.run_model_cb()

    def menu(self):
        menubar = QMenuBar(self)
        menubar.setNativeMenuBar(False)

        stylesheet = """ 
            QMenuBar {color: black;}
            QMenuBar::item:selected {background: white;}  # dodgerblue
            QMenuBar::item:pressed {background: white;}  # dodgerblue
            """
        # QString style = "QMenuBar::item:selected { background: white; } QMenuBar::item:pressed {  background: white; }"
        menubar.setStyleSheet("color: black")

        #--------------
        studio_menu = menubar.addMenu('&Studio')
        studio_menu.addAction("About", self.about_studio)
        studio_menu.addAction("Settings", self.settings_studio_cb)
        if not self.nanohub_flag:
            add_menu_separator(studio_menu)
            studio_menu.addAction("Quit", quit_cb)

        #-----
        file_menu = menubar.addMenu('&File')
        if self.nanohub_flag:
            pass   # rwh Feb 2025

        #--------------
        else:
            self.download_menu = None

            if not self.galaxy_flag:
                file_menu.addAction("Open .xml", self.open_as_cb, QtGui.QKeySequence('Ctrl+o'))
                file_menu.addAction("Save .xml", self.save_cb, QtGui.QKeySequence('Ctrl+s'))
                file_menu.addAction("Save as .xml", self.save_as_cb)

                #------
                add_menu_separator(file_menu)
                user_proj_menu = file_menu.addMenu("User project")
                user_proj_menu.addAction("Save", self.save_user_proj_cb)
                user_proj_menu.addAction("Load", self.load_user_proj_cb)

                add_menu_separator(file_menu)

                if PHYSIBOSS_MODELS_IMPORTED and self.physiboss_models_flag:
                    self.physiboss_models_menu = file_menu.addMenu("Load from PhysiBoSS-Models")
                    try:
                        for model in self.physiboss_models_db.all():
                            if len(self.physiboss_models_db.versions(model)) == 1:
                                self.physiboss_models_menus.update(
                                    {model: self.physiboss_models_menu.addAction(f"  {model}", lambda m=model: self.load_physiboss_model_cb(m))}
                                )
                            else:
                                versions_menus = []
                                versions_menu = self.physiboss_models_menu.addMenu(f"  {model}")

                                for version in self.physiboss_models_db.versions(model):
                                    action = versions_menu.addAction(f"  {version}", (lambda m=model, v=version: self.load_physiboss_model_cb(m, v)))
                                    versions_menus.append((version, action))
                                self.physiboss_models_menus.update(
                                    {model: (versions_menu, versions_menus)}
                                )
                    except:
                        pass

            else:   # Galaxy options
                file_menu.addAction("Open", self.open_as_cb)
                file_menu.addAction("Save project", lambda: save_project_galaxy_ui(self))
                file_menu.addAction("Load project", lambda: load_project_galaxy_history(self))
                file_menu.addAction("Save sim output", lambda: save_output_galaxy_ui(self))

            #------
            add_menu_separator(file_menu)
            file_menu.addAction("Export project - GitHub", self.project_io.export_project_github)
            file_menu.addAction("Import project - GitHub", self.project_io.import_project_github)

            if not self.galaxy_flag:
                add_menu_separator(file_menu)
                # generate a .simularium output file using results in the output dir
                file_menu.addAction("Simularium export", self.simularium_cb)

                if self.uq_flag:
                    # plot simulations stored in a UQ-PhysiCell database (optional uq_physicell package)
                    file_menu.addAction("Import UQ-PhysiCell database", lambda: open_uq_database_cb(self))

            if self.samples_flag:
                add_menu_separator(file_menu)
                self.sample_models_menu = file_menu.addMenu("Load sample")
                self.sample_models_menu.addAction("zombies & villagers", self.load_zombies_villagers_cb)
                self.sample_models_menu.addAction("cancer,immune,drug", self.load_cancer_immune_drug_cb)
                self.sample_models_menu.addAction("template", self.template_sample_cb)


        #-------------------------
        if self.model3D_flag:
            view3D_menu = menubar.addMenu('&View')
            view3D_menu.triggered.connect(self.view3D_cb)
            vis3D_filterUI_act = view3D_menu.addAction("Plot options", self.filterUI_cb)

        else:  # just 2D view
            if self.studio_flag:
                view_menu = menubar.addMenu('&View')
                view_menu.triggered.connect(self.view2D_cb)

                vis2D_filterUI_act = view_menu.addAction("Plot options", self.filterUI_cb)
                if not self.nanohub_flag:
                    vis2D_model_summary_act = view_menu.addAction("Model summary", self.model_summary_cb)

        if self.galaxy_flag:
            misc_menu = menubar.addMenu('&Misc')
#            misc_menu.addAction("get from History", self.get_galaxy_history_cb)

            # self.download_menu = misc_menu.addMenu('put on History')
            # self.download_config_item = self.download_menu.addAction("current config .xml", lambda: download_config_galaxy(self))
            # self.download_zipped_csv_item = self.download_menu.addAction("all_csv.zip", lambda: download_zipped_csv_galaxy(self))
            # self.download_all_zipped_item = self.download_menu.addAction("all_output.zip", lambda: download_all_zipped_galaxy(self))

            add_menu_separator(misc_menu)
            misc_menu.addAction("Python shell", self.open_python_shell_cb)

        if not self.nanohub_flag and not self.galaxy_flag:
            action_menu = menubar.addMenu('&Action')
            action_menu.addAction("Run", self.run_model_cb, QtGui.QKeySequence('Ctrl+r'))

            help_menu = menubar.addMenu('&Help')
            # help_menu.triggered.connect(self.open_help_url)
            guide_act = help_menu.addAction("User Guide (link)", self.open_help_url)
            issues_act = help_menu.addAction("Create Issue (link)", self.create_issue_url)

        # on Galaxy, use ctl-shift; on Mac, cmd-shift (although probably don't need on desktop Studio)
        QShortcut(QtGui.QKeySequence('Ctrl+Shift+P'), self, self.open_python_shell_cb)

        menubar.adjustSize()  # Argh. Otherwise, only 1st menu appears, with ">>" to others!

    def open_python_shell_cb(self):
        self._python_shell = open_python_shell(parent=self, local_vars={'studio': self})

    def open_help_url(self):
        url = QtCore.QUrl('https://github.com/PhysiCell-Tools/Studio-Guide/blob/main/README.md')
        if not QtGui.QDesktopServices.openUrl(url):
            QtGui.QMessageBox.warning(self, 'Open Url', 'Could not open URL')

    def create_issue_url(self):
        url = QtCore.QUrl('https://github.com/PhysiCell-Tools/PhysiCell-Studio/issues')
        if not QtGui.QDesktopServices.openUrl(url):
            QtGui.QMessageBox.warning(self, 'Open Url', 'Could not open URL')

    def reset_xml_root(self):
        self.celldef_tab.clear_custom_data_tab()
        self.celldef_tab.param_d.clear()  # seems unnecessary as being done in populate_tree. argh.
        self.celldef_tab.current_cell_def = None
        self.celldef_tab.cell_adhesion_affinity_celltype = None

        self.microenv_tab.param_d.clear()

        # print(f"\nreset_xml_root() self.tree = {self.tree}")
        self.xml_root = self.tree.getroot()
        # print(f"reset_xml_root() self.xml_root = {self.xml_root}")

        if self.pkpd_flag and not xml_has_pkpd_elements(self.xml_root):
            pkpd_not_found_notice()
        elif not self.pkpd_flag and xml_has_pkpd_elements(self.xml_root):
            pkpd_flag_missing_notice()

        self.config_tab.xml_root = self.xml_root
        self.microenv_tab.xml_root = self.xml_root
        self.celldef_tab.xml_root = self.xml_root
        self.user_params_tab.xml_root = self.xml_root

        self.config_tab.fill_gui()
        self.ics_tab.fill_gui()  # New Aug 2023

        if self.model3D_flag and self.xml_root.find(".//domain//use_2D").text.lower() == 'true':
            print("You're running a 3D Studio, but the model is 2D")
            msgBox = QMessageBox()
            msgBox.setIcon(QMessageBox.Information)
            msgBox.setText('The model has been loaded; however, it is 2D and you are running the 3D (plotting) Studio. You may want to run a new Studio without 3D, i.e., no "-3", for this 2D model.')
            msgBox.setStandardButtons(QMessageBox.Ok)
            returnValue = msgBox.exec()

        self.microenv_tab.clear_gui()
        self.microenv_tab.populate_tree()

        self.celldef_tab.config_path = self.current_xml_file
        self.celldef_tab.fill_substrates_comboboxes()   # do before populate_tree_cell_defs
        populate_tree_cell_defs(self.celldef_tab, self.skip_validate_flag, pkpd_flag=self.pkpd_flag)

        self.celldef_tab.fill_celltypes_comboboxes()

        if self.rules_flag:
            self.rules_tab.xml_root = self.xml_root
            self.rules_tab.clear_rules()
            self.rules_tab.fill_gui()   # do *after* populate_cell_defs() 

        if self.studio_flag:
            self.ics_tab.reset_info()

        self.microenv_tab.celldef_tab = self.celldef_tab

        self.user_params_tab.clear_gui()
        self.user_params_tab.fill_gui()

    def update_ICs_tab(self):
        print("\n\n-------------------------------- studio.py: update_ICs_tab():  getcwd=",os.getcwd())
        print("        self.current_xml_file =  ",self.current_xml_file )
        # file_str = os.path.join(os.getcwd(), file_str)

        print("self.config_tab.cells_csv.isChecked() = ",self.config_tab.cells_csv.isChecked())
        if self.config_tab.cells_csv.isChecked():
            try:
                ics_file = Path(os.getcwd(), self.config_tab.csv_folder.text(),  self.config_tab.csv_file.text() )
                print("   studio.py: update_ICs_tab(), ics_file=",ics_file.resolve() )
                if ics_file.is_file:
                    print("   studio.py: update_ICs_tab(), VALID is_file")
                    self.ics_tab.reset_info()
                    self.ics_tab.import_from_file(str(ics_file))
            except:
                print("   studio.py: update_ICs_tab(), error trying to import ICs file")
        else:
            self.ics_tab.reset_info()
            self.ics_tab.clear_cb()
            

    def update_vis_tab(self):
        self.vis_tab.clear_plot()


    def show_sample_model(self):
        logging.debug(f'studio: show_sample_model(): self.config_file = {self.config_file}')
        # print(f'\nstudio: show_sample_model(): self.config_file = {self.config_file}')
        try:
            self.tree = ET.parse(self.config_file)
        except:
            self.show_error_message(f"Error: unable to parse XML file {self.config_file}")
            return

        # print(f'studio: show_sample_model(): self.tree = {self.tree}')
        if self.studio_flag:
            self.run_tab.tree = self.tree  #rwh
        # self.xml_root = self.tree.getroot()
        self.reset_xml_root()
        self.setWindowTitle(self.title_prefix + self.config_file)
        if self.model3D_flag:
            self.vis_tab.reset_domain_box()

        self.update_vis_tab()
        self.update_ICs_tab()


    def open_as_cb(self):
        # filePath = QFileDialog.getOpenFileName(self,'',".",'*.xml')
        filePath = QFileDialog.getOpenFileName(self,'',".")
        # print("\n\nopen_as_cb():  filePath=",filePath)
        full_path_model_name = filePath[0]
        # print("\n\nopen_as_cb():  full_path_model_name =",full_path_model_name )
        logging.debug(f'\nstudio.py: open_as_cb():  full_path_model_name ={full_path_model_name}')
        # if (len(full_path_model_name) > 0) and Path(full_path_model_name):
        if (len(full_path_model_name) > 0) and Path(full_path_model_name).is_file():
            # print("open_as_cb():  filePath is valid")
            logging.debug(f'     filePath is valid')
            # print("           len(full_path_model_name) = ", len(full_path_model_name) )
            logging.debug(f'     len(full_path_model_name) = {len(full_path_model_name)}' )
            # fname = os.path.basename(full_path_model_name)
            self.current_xml_file = full_path_model_name

            self.config_file = self.current_xml_file
            # print("open_as_cb():  self.config_file = ",self.config_file)
            if self.studio_flag:
                self.run_tab.config_file = self.current_xml_file
                # print("open_as_cb():  setting run_tab.config_file = ",self.run_tab.config_file)
                self.run_tab.config_xml_name.setText(self.current_xml_file)

            self.show_sample_model()
            self.vis_tab.update_output_dir(self.config_tab.folder.text())
            # self.reset_xml_root()   #rwh - done in show_sample_model

        else:
            print("open_as_cb():  full_path_model_name is NOT valid")


    def indent(elem, level=0):
        i = "\n" + level*"  "
        if len(elem):
            if not elem.text or not elem.text.strip():
                elem.text = i + "  "
            if not elem.tail or not elem.tail.strip():
                elem.tail = i
            for elem in elem:
                indent(elem, level+1)
            if not elem.tail or not elem.tail.strip():
                elem.tail = i
        else:
            if level and (not elem.tail or not elem.tail.strip()):
                elem.tail = i


    #---------------------------------
    def save_as_cb(self):
        # print("------ save_as_cb():")
        self.celldef_tab.check_valid_cell_defs()

        if not self.update_xml_from_gui():
            return
        
        filePath = QFileDialog.getSaveFileName(self,'',".")
        full_path_model_name = filePath[0]
        if (len(full_path_model_name) > 0) and Path(full_path_model_name):
            orig_file_name = self.current_xml_file
            self.current_xml_file =full_path_model_name 

            if full_path_model_name[-4:] != ".xml":
                print("missing .xml suffix")
                msgBox = QMessageBox()
                msgBox.setIcon(QMessageBox.Information)
                msgBox.setText("Missing a .xml suffix. Continue?")
                msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
                returnValue = msgBox.exec()
                if returnValue == QMessageBox.Cancel:
                    return
        else:
            return

        try:
            self.tree.write(self.current_xml_file)
            pretty_print(self.current_xml_file, self.current_xml_file)

            # Revert/retain original .xml file
            self.current_xml_file = orig_file_name

            msgBox = QMessageBox()
            msgBox.setIcon(QMessageBox.Information)
            msgBox.setText("Note: you need to File->Open this newly saved file to load it into the Studio.")
            msgBox.setStandardButtons(QMessageBox.Ok)
            returnValue = msgBox.exec()

        except CellDefException as e:
            self.show_error_message(str(e) + " : save_as_cb(): Error: Please finish the definition before saving.")


    def save_cb(self):
        self.celldef_tab.check_valid_cell_defs()

        if not self.user_params_tab.validate_utable():
            return

        try:
            self.celldef_tab.config_path = self.current_xml_file
            self.config_file = self.current_xml_file

            if not self.update_xml_from_gui():
                return

            self.setWindowTitle(self.title_prefix + self.current_xml_file)

            self.tree.write(self.current_xml_file)
            pretty_print(self.current_xml_file, self.current_xml_file)

        except CellDefException as e:
            self.show_error_message(str(e) + " : save_cb(): Error: Please finish the definition before saving.")

    #---------------------------------
    def update_xml_from_gui(self):
        if not self.pkpd_flag and xml_has_pkpd_elements(self.xml_root):
            if not confirm_save_without_pkpd():
                return False

        if not self.user_params_tab.validate_utable():
            self.run_tab.enable_run(True)
            return False

        if not self.config_tab.fill_xml():
            return False
        if not self.microenv_tab.fill_xml():
            return False
        self.celldef_tab.fill_xml()
        self.user_params_tab.fill_xml()
        if self.rules_flag:
            self.rules_tab.fill_xml()
        
        return True

    #---------------------------------
    def save_user_proj_cb(self):
        if not os.path.isfile(os.path.join(self.current_dir, "main.cpp")):
            msgBox = QMessageBox()
            msgBox.setIcon(QMessageBox.Information)
            msgBox.setText("Warning: You do not seem to be in a PhysiCell root directory since there is no main.cpp. Continue?")
            msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
            returnValue = msgBox.exec()
            if returnValue == QMessageBox.Cancel:
                return

        # Save the xml changes before copying files to new folder
        self.save_cb()
        dialog = QFileDialog(self)
        dialog.setFileMode(QFileDialog.Directory)
        folder_path = dialog.getExistingDirectory(None, "Select project folder","user_projects",QFileDialog.ShowDirsOnly)
        if len(folder_path) == 0:   # User hit Cancel on dialog
            print("Canceled - will not attempt to save project.")
            return

        for f in ["main.cpp", "Makefile", "VERSION.txt"]:
            try:
                shutil.copy(f, folder_path)
            except:
                print(f"--- Warning: cannot save {f}")
        #---------
        subdir = Path(folder_path, "config")
        try:
            os.makedirs(subdir)
        except:
            print(f"--- Warning: {subdir} already exists.")

        try:
            for f in glob.glob("config/*"):
                shutil.copy(f, subdir)
        except:
            print(f"--- Warning: cannot copy files in config/*")

        # Also copy the config file specified in the Run tab (it might not be in /config !)
        try:
            shutil.copy(self.current_xml_file, subdir)
        except:
            print(f"--- Warning: cannot copy {self.current_xml_file} to /config")

        #---------
        subdir = Path(folder_path, "custom_modules")
        try:
            os.makedirs(subdir)
        except:
            print(f"--- Warning: {subdir} already exists.")

        try:
            for f in glob.glob("custom_modules/*"):
                shutil.copy(f, subdir)
        except:
            print(f"--- Warning: cannot copy custom_modules/*")


    #---------------------------------
    def extract_subdir(self, zip_path, subdir, dest):
        prefix = subdir.rstrip('/') + '/'
        # os.makedirs(dest, exist_ok=True)
        with zipfile.ZipFile(zip_path) as zf:
            for member in zf.namelist():
                print(f"extract_subdir(): {member} ")
                if member.startswith(prefix) and not member.endswith('/'):
                    # Strip the subdir prefix
                    relative = member[len(prefix):]
                    target = os.path.join(dest, relative)
                    # os.makedirs(os.path.dirname(target), exist_ok=True)
                    with zf.open(member) as src, open(target, 'wb') as dst:
                        # print(f"-- extracting {src} to {dst}")
                        shutil.copyfileobj(src, dst)

    def load_zombies_villagers_cb(self):
        url = "https://github.com/physicell-training/essentials/blob/main/code/zombies_and_villagers.zip?raw=true"
        urllib.request.urlretrieve(url, "sample.zip")
        # just extract the zombies_and_villagers/config  into /config
        self.extract_subdir("sample.zip", "zombies_and_villagers/config", "config")

        try:
            time.sleep(1)
            self.load_model("PhysiCell_settings")
        except:
            msgBox = QMessageBox()
            msgBox.setIcon(QMessageBox.Information)
            msgBox.setText("Error loading config/PhysiCell_settings.xml.")
            msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
            returnValue = msgBox.exec()

    def load_cancer_immune_drug_cb(self):
        url = "https://github.com/physicell-training/essentials/blob/main/code/basic_cancer_immune_drug.zip?raw=true"
        urllib.request.urlretrieve(url, "sample.zip")
        # just extract the zombies_and_villagers/config  into /config
        self.extract_subdir("sample.zip", "basic_cancer_immune_drug/config", "config")

        try:
            time.sleep(1)
            self.load_model("PhysiCell_settings")
        except:
            msgBox = QMessageBox()
            msgBox.setIcon(QMessageBox.Information)
            msgBox.setText("Error loading config/PhysiCell_settings.xml.")
            msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
            returnValue = msgBox.exec()

    def template_sample_cb(self):
        from_file = os.path.join("config", "template.xml")
        to_file = os.path.join("config", "PhysiCell_settings.xml")
        try:
            shutil.copy(from_file, to_file)
        except:
            print(f"--- Warning: cannot copy {from_file} to {to_file}")

        try:
            time.sleep(1)
            self.load_model("PhysiCell_settings")
        except:
            msgBox = QMessageBox()
            msgBox.setIcon(QMessageBox.Information)
            msgBox.setText("Error loading config/PhysiCell_settings.xml.")
            msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
            returnValue = msgBox.exec()

    #---------------------------------
    def load_physiboss_model_cb(self, model_name, version=None):
        print(f"studio.py: load_physiboss_model_cb(): model_name={model_name}, version={version}")
        try:
            if model_name not in self.physiboss_models_db.all():
                print(f"--- Warning: {model_name} not found in physiboss_models_db")
                return
            for menu in self.physiboss_models_menus.values():
                if isinstance(menu, QAction):
                    if menu.text().startswith("✓"):
                        menu.setText(f" {menu.text()[1:]}")
                elif isinstance(menu, tuple):
                    if menu[0].title().startswith("✓"):
                        menu[0].setTitle(f" {menu[0].title()[1:]}")
                        for _, menu_version in menu[1]:
                            if menu_version.text().startswith("✓"):
                                menu_version.setText(f" {menu_version.text()[1:]}")
                                
            if isinstance(self.physiboss_models_menus[model_name], QAction):
                self.physiboss_models_menus[model_name].setText(f"✓{self.physiboss_models_menus[model_name].text()[1:]}")
            elif isinstance(self.physiboss_models_menus[model_name], tuple):
                self.physiboss_models_menus[model_name][0].setTitle(f"✓{self.physiboss_models_menus[model_name][0].title()[1:]}")
                if version is not None:
                    for t_version, menu_version in self.physiboss_models_menus[model_name][1]:
                        if t_version == version:
                            menu_version.setText(f"✓{menu_version.text()[1:]}")
                else:
                    self.physiboss_models_menus[model_name][1][0].setTitle(f"✓ {self.physiboss_models_menus[model_name][1][0].title()[1:]}")
            # self.physiboss_models_menus[model_name].setChecked(True)  # disable menu item
            
            self.run_tab.cancel_model_cb()
            self.physiboss_models_db.download_model(model_name, os.getcwd(), version=version,backup=True)
            # print(f"studio.py: model {model_name} loaded")
            
            self.current_xml_file = os.path.join(os.getcwd(), self.physiboss_models_db.current_model_info()['config'][0])
            self.config_file = self.current_xml_file

            self.show_sample_model()
            self.run_tab.config_xml_name.setText(self.current_xml_file)
            self.run_tab.exec_name.setText(os.path.join(os.getcwd(), self.physiboss_models_db.current_model_info()['binary']))
            
            if "__separator__" not in self.physiboss_models_menus:
                self.physiboss_models_menus.update({"__separator__": self.physiboss_models_menu.addSeparator()})
                self.physiboss_models_menus.update({"__config_selector__": self.physiboss_models_menu.addMenu("Select configuration")})
            else:
                for config in self.physiboss_models_configs.values():
                    self.physiboss_models_menus["__config_selector__"].removeAction(config)
                    # del config  # remove old config menus
                    
            self.physiboss_models_configs = {}
            i=0
            for config in self.physiboss_models_db.current_model_info()['config']:
                label = ("✓" if i==0 else " ") + " " + config
                config_menu = self.physiboss_models_menus["__config_selector__"].addAction(label, lambda c=config: self.load_physiboss_config_cb(c))
                self.physiboss_models_configs.update({config: config_menu})
                i+=1

        except:
            msgBox = QMessageBox()
            msgBox.setText(f'Unable to do load_physiboss_model_cb(). It requires being online.')
            msgBox.setStandardButtons(QMessageBox.Ok)
            returnValue = msgBox.exec()
        

    def load_physiboss_config_cb(self, config):
        print(f"studio.py: load_physiboss_config_cb(): model_name={config}")
        print(self.physiboss_models_configs)
        self.run_tab.cancel_model_cb()
        for _, config_menu in self.physiboss_models_configs.items():
            if config_menu.text().startswith("✓"):
                config_menu.setText(f" {config_menu.text()[1:]}")
        self.physiboss_models_configs[config].setText(f"✓{self.physiboss_models_configs[config].text()[1:]}")
        self.current_xml_file = os.path.join(os.getcwd(), config)
        
        self.config_file = self.current_xml_file

        self.show_sample_model()
        self.run_tab.config_xml_name.setText(self.current_xml_file)
        
    #---------------------------------
    def load_user_proj_studio_template(self, proj_path):
        try:
            for f in ["main.cpp", "Makefile"]:
                try:
                    f2 = os.path.join(proj_path, f)
                    shutil.copy(f2, '.')
                    # print(f"copy {f2} to root")
                except:
                    print(f"--- Warning: cannot copy {f2}")

            old = os.path.join("config", "PhysiCell_settings.xml")
            bkup = os.path.join("config", "PhysiCell_settings-backup.xml")
            try:
                shutil.copy(old, bkup)
            except:
                print(f"--- Warning: cannot copy {old} to {bkup}")

            for d in ["config", "custom_modules"]:
                d1 = os.path.join(proj_path, d)
                # print(f"d1 = {d1}")
                for f in glob.glob(str(d1) + "/*"):
                    # print(f"copying {f} to {d}")
                    shutil.copy(f, d)

        except:
            msgBox = QMessageBox()
            msgBox.setIcon(QMessageBox.Information)
            msgBox.setText("load_user_proj_cb(): Possible failure. See terminal output.")
            msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
            returnValue = msgBox.exec()

    #---------------------------------
    def load_user_proj_cb(self):
        try:
            dialog = QFileDialog(self)
            dialog.setFileMode(QFileDialog.Directory)
            folder_path = dialog.getExistingDirectory(None, "Select project folder","user_projects",QFileDialog.ShowDirsOnly)
            # print("load_user_proj_cb():  folder_path=",folder_path)
            if len(folder_path) == 0:   # User hit Cancel on dialog
                print("Canceled - will not attempt to load project.")
                return

            for f in ["main.cpp", "Makefile"]:
                try:
                    f2 = os.path.join(folder_path, f)
                    shutil.copy(f2, '.')
                    # print(f"copy {f2} to root")
                except:
                    print(f"--- Warning: cannot copy {f2}")

            for d in ["config", "custom_modules"]:
                d1 = os.path.join(folder_path, d)
                # print(f"d1 = {d1}")
                for f in glob.glob(str(d1) + "/*"):
                    print(f"copying {f} to {d}")
                    shutil.copy(f, d)

            try:
                time.sleep(1)
                self.load_model("PhysiCell_settings")
            except:
                msgBox = QMessageBox()
                msgBox.setIcon(QMessageBox.Information)
                msgBox.setText("Error loading config/PhysiCell_settings.xml. Perhaps your user_project did not define it. You can File->Open a .xml manually.")
                msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
                returnValue = msgBox.exec()


        except:
            msgBox = QMessageBox()
            msgBox.setIcon(QMessageBox.Information)
            msgBox.setText("load_user_proj_cb(): Possible failure. See terminal output.")
            msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
            returnValue = msgBox.exec()

    #---------------------------------
    def validate_cb(self):  # not used currently
        msgBox = QMessageBox()
        msgBox.setIcon(QMessageBox.Information)
        msgBox.setText("Validation not yet implemented.")
        msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)

        returnValue = msgBox.exec()

    def view2D_cb(self, action):
        # print("view2D_cb(): ",action.text())
        if action.text().find("aspect") >= 0:
            self.vis_tab.view_aspect_toggle_cb(action.isChecked())
        elif action.text().find("shading") >= 0:
             self.vis_tab.shading_toggle_cb(action.isChecked())
        elif action.text().find("voxel") >= 0:
             self.vis_tab.voxel_grid_toggle_cb(action.isChecked())
        elif action.text().find("mechanics") >= 0:
             self.vis_tab.mechanics_grid_toggle_cb(action.isChecked())
        return

    def view3D_cb(self, action):
        # logging.debug(f'studio.py: view3D_cb: {action.text()}, {action.isChecked()}')
        if "XY slice" in action.text():
            self.vis_tab.xy_slice_toggle_cb(action.isChecked())
        elif "YZ slice" in action.text():
            self.vis_tab.yz_slice_toggle_cb(action.isChecked())
        elif "XZ slice" in action.text():
            self.vis_tab.xz_slice_toggle_cb(action.isChecked())

        elif "XY clip" in action.text():
            self.vis_tab.xy_clip_toggle_cb(action.isChecked())
        elif "YZ clip" in action.text():
            self.vis_tab.yz_clip_toggle_cb(action.isChecked())
        elif "XZ clip" in action.text():
            self.vis_tab.xz_clip_toggle_cb(action.isChecked())

        elif "voxels" in action.text():
            self.vis_tab.voxels_toggle_cb(action.isChecked())
        elif "Axes" in action.text():
            self.vis_tab.axes_toggle_cb(action.isChecked())
        elif "contour" in action.text():
            pass
        return

    def show_error_message(self, message):
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Critical)
        msg.setText(message)
        msg.setWindowTitle("Error")
        msg.setFixedWidth(500)
        msg.exec_()

    def show_info_message(self, message):
        msgBox = QMessageBox()
        msgBox.setIcon(QMessageBox.Information)
        msgBox.setText(message)
        msgBox.setStandardButtons(QMessageBox.Ok)
        msgBox.exec_()

    def load_model(self,name):
        # print("-------- load_model(): name=",name)
        if self.studio_flag:
            self.run_tab.cancel_model_cb()  # if a sim is already running, cancel it
            self.vis_tab.physiboss_vis_checkbox = None    # default: assume a non-boolean intracellular model
            self.vis_tab.physiboss_vis_flag = False
            if self.vis_tab.physiboss_vis_checkbox:
                self.vis_tab.physiboss_vis_checkbox.setChecked(False)
        # print("-------- load_model(): #2")

        try:
            # print("-------- doing chdir")
            os.chdir(self.current_dir)  # just in case we were in /tmpdir (and it crashed/failed, leaving us there)
        except:
            print(f"Unable to chdir to {self.current_dir}")

        self.current_xml_file = os.path.join("config", name + ".xml")
        logging.debug(f'studio.py: load_model(): self.current_xml_file= {self.current_xml_file}')

        logging.debug(f'studio.py: load_model(): {self.xml_root.find(".//cell_definitions//cell_rules")}')

        if self.studio_flag:
            self.run_tab.config_xml_name.setText(self.current_xml_file)
            self.run_tab.config_file = self.current_xml_file

        self.config_file = self.current_xml_file
        self.show_sample_model()

    #----------------------
    def simularium_cb(self):
        # print("---- Simularium export coming soon...")
        print(f"---- begin Simularium file creation (simularium_installed={simularium_installed})...")
        msgBox = QMessageBox()
        msgBox.setIcon(QMessageBox.Information)
        # msgBox.setText("Simularium export coming soon." + "simularium_installed is " + str(simularium_installed))
        if not simularium_installed:
            msgBox.setText("The simulariumio module is not installed. You can try to: pip install simulariumio")
            msgBox.setStandardButtons(QMessageBox.Ok)
            returnValue = msgBox.exec()
            return
        # if returnValue == QMessageBox.Ok:
            # print('OK clicked')
            
        msgBox.setText("Proceed to generate a Simularium object from your output data?")
        msgBox.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
        returnValue = msgBox.exec()
        if returnValue == QMessageBox.Cancel:
            return

        self.vis_tab.convert_to_simularium(self.current_xml_file)
        print("---- Simularium file created.")
        return

    #-------  Leave these for nanoHUB ---------------
    def template_cb(self):
        self.load_model("template")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./project.exe')
            else:  
                self.run_tab.exec_name.setText('./project')

    def biorobots_cb(self):
        # self.load_model("biorobots")
        # self.load_model("biorobots_flat")
        self.load_model("biorobots")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./biorobots.exe')
            else:  
                self.run_tab.exec_name.setText('./biorobots')

    def tumor_immune_cb(self):
        self.load_model("tumor_immune")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./project.exe')
            else:  
                self.run_tab.exec_name.setText('./project')

    def cancer_biorobots_cb(self):
        self.load_model("cancer_biorobots")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./cancer_biorobots.exe')
            else:  
                self.run_tab.exec_name.setText('./cancer_biorobots')

    def hetero_cb(self):
        self.load_model("heterogeneity")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./heterogeneity.exe')
            else:  
                self.run_tab.exec_name.setText('./heterogeneity')

    def pred_prey_cb(self):
        self.load_model("pred_prey_farmer")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./pred_prey.exe')
            else:  
                self.run_tab.exec_name.setText('./pred_prey')

    def virus_mac_cb(self):
        self.load_model("virus_macrophage")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./virus-sample.exe')
            else:  
                self.run_tab.exec_name.setText('./virus-sample')

    def worm_cb(self):
        self.load_model("worm")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./worm.exe')
            else:  
                self.run_tab.exec_name.setText('./worm')

    def interactions_cb(self):
        self.load_model("interactions")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./interaction_demo.exe')
            else:  
                self.run_tab.exec_name.setText('./interaction_demo')

    def mechano_cb(self):
        self.load_model("mechano")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./mechano.exe')
            else:  
                self.run_tab.exec_name.setText('./mechano')

    def cancer_immune_cb(self):
        self.load_model("cancer_immune3D_flat")
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./cancer_immune_3D.exe')
            else:  
                self.run_tab.exec_name.setText('./cancer_immune_3D')

    def physiboss_cell_lines_cb(self):
        self.load_model("physiboss")
        # self.vis_tab.physiboss_vis_checkbox = None    # done in load_model
        if self.studio_flag:
            if platform.system() == "Windows":
                self.run_tab.exec_name.setText('./PhysiBoSS_Cell_Lines.exe')
            else:  
                self.run_tab.exec_name.setText('./PhysiBoSS_Cell_Lines')

    def subcell_cb(self):
        self.load_model("subcellular_flat")

    def covid19_cb(self):
        self.load_model("covid19_v5_flat")

    def test_gui_cb(self):
        self.load_model("test-gui")

    #-----------------------------------------------------------------
    # Used for downloading config file and output files from nanoHUB
    def message(self, s):
        # self.text.appendPlainText(s)
        print('studio.py: message(): ',s)

    def handle_stderr(self):
        data = self.p.readAllStandardError()
        stderr = bytes(data).decode("utf8")
        self.message(stderr)

    def handle_stdout(self):
        data = self.p.readAllStandardOutput()
        stdout = bytes(data).decode("utf8")
        self.message(stdout)

    def handle_state(self, state):
        states = {
            QProcess.NotRunning: 'Not running',
            QProcess.Starting: 'Starting',
            QProcess.Running: 'Running',
        }
        state_name = states[state]
        self.message(f"State changed: {state_name}")

    def process_finished(self):
        self.message("Download process finished.")
        print("-- download finished.")
        self.p = None


    #---------- nanoHUB functions
    def upload_config_cb(self):
        if self.nanohub_flag:
            cwd = os.getcwd()
            logging.debug(f'upload_config_cb(): cwd={cwd}')
            try:
                logging.debug(f'upload_config_cb(): pre- importfile mymodel.xml')
                os.system("importfile mymodel.xml")
                logging.debug(f'upload_config_cb(): post- importfile mymodel.xml')
            except:
                logging.debug(f'upload_config_cb(): failed try: Unable to importfile mymodel.xml')

            logging.debug(f'upload_config_cb(): pre- self.load_model')
            self.load_model("mymodel")
            logging.debug(f'upload_config_cb(): post- self.load_model')

    def upload_rules_cb(self):
        if self.nanohub_flag:
            cwd = os.getcwd()
            logging.debug(f'upload_rules_cb(): cwd={cwd}')
            try:
                logging.debug(f'upload_rules_cb(): pre- importfile myrules.csv')
                os.system("importfile myrules.csv")
                logging.debug(f'upload_rules_cb(): post- importfile myrules.csv')
            except:
                logging.debug(f'upload_rules_cb(): failed try: Unable to importfile myrules.csv')

    def upload_cells_cb(self):
        if self.nanohub_flag:
            cwd = os.getcwd()
            logging.debug(f'upload_cells_cb(): cwd={cwd}')
            try:
                logging.debug(f'upload_cells_cb(): pre- importfile mycells.csv')
                os.system("importfile mycells.csv")
                logging.debug(f'upload_cells_cb(): post- importfile mycells.csv')
            except:
                logging.debug(f'upload_cells_cb(): failed try: Unable to importfile mycells.csv')

    #----------------------------------
    def download_config_cb(self):
        if self.nanohub_flag:
            try:
                if self.p is None:  # No process running.
                    self.debug_tab.add_msg("   self.p is None; create QProcess()")
                    self.debug_tab.add_msg("  cwd= " + os.getcwd())
                    self.debug_tab.add_msg("doing: exportfile config.xml")
                    self.p = QProcess()
                    self.p.readyReadStandardOutput.connect(self.handle_stdout)
                    self.p.readyReadStandardError.connect(self.handle_stderr)
                    self.p.stateChanged.connect(self.handle_state)
                    self.p.finished.connect(self.process_finished)  # Clean up once complete.
                    self.p.start("exportfile config.xml")
                else:
                    self.debug_tab.add_msg("   self.p is NOT None; just return!")
            except:
                self.message("Unable to download config.xml")
                print("Unable to download config.xml")
                self.p = None
        return

    def download_rules_cb(self):
        if self.nanohub_flag:
            try:
                if self.p is None:  # No process running.
                    self.p = QProcess()
                    self.p.readyReadStandardOutput.connect(self.handle_stdout)
                    self.p.readyReadStandardError.connect(self.handle_stderr)
                    self.p.stateChanged.connect(self.handle_state)
                    self.p.finished.connect(self.process_finished)  # Clean up once complete.

                    self.p.start("exportfile rules.csv")
                else:
                    self.debug_tab.add_msg(" download_rules_cb():  self.p is NOT None; just return!")
            except:
                self.message("Unable to download rules.csv")
                print("Unable to download rules.csv")
                self.p = None
        return

    def download_output_cb(self):
        if self.nanohub_flag:
            try:
                if self.p is None:  # No process running.
                    self.p = QProcess()
                    self.p.readyReadStandardOutput.connect(self.handle_stdout)
                    self.p.readyReadStandardError.connect(self.handle_stderr)
                    self.p.stateChanged.connect(self.handle_state)
                    self.p.finished.connect(self.process_finished)  # Clean up once complete.

                    # file_str = os.path.join(self.output_dir, '*.svg')
                    file_str = "*"  # cwd is tmpdir
                    print('-------- download_output_cb): zip up all ',file_str)
                    with zipfile.ZipFile('pcstudio_output.zip', 'w') as myzip:
                        for f in glob.glob(file_str):
                            myzip.write(f, os.path.basename(f))   # 2nd arg avoids full filename 
                    self.p.start("exportfile pcstudio_output.zip")
                else:
                    # self.debug_tab.add_msg(" download_svg_cb():  self.p is NOT None; just return!")
                    print(" download_output_cb():  self.p is NOT None; just return!")
            except:
                self.message("Unable to download pcstudio_output.zip")
                print("Unable to download pcstudio_output.zip")
                self.p = None
        return


    def download_csv_cb(self):
        if self.nanohub_flag:
            # self.debug_tab.add_msg("download_csv_cb() ------------")
            # self.debug_tab.add_msg("        home_dir= "+self.home_dir)

            try:
                if self.p is None:  # No process running.
                    logging.debug(f'download_csv_cb(): before QProcess()')
                    self.p = QProcess()
                    logging.debug(f'download_csv_cb(): after QProcess()')
                    self.p.readyReadStandardOutput.connect(self.handle_stdout)
                    self.p.readyReadStandardError.connect(self.handle_stderr)
                    self.p.stateChanged.connect(self.handle_state)
                    self.p.finished.connect(self.process_finished)  # Clean up once complete.

                    logging.debug(f'download_csv_cb(): before files_str()')
                    files_str = os.path.join('.','*.csv')
                    logging.debug(f'download_csv_b(): files_str={files_str}')
                    # files_l = glob.glob(files_str)
                    # logging.debug(f'download_csv_b(): files_l={files_l}')
                    # self.debug_tab.add_msg("   files_l="+files_l)
                    # self.debug_tab.add_msg("   next, zip all .csv")
                    with zipfile.ZipFile('csv.zip', 'w') as myzip:
                        for f in glob.glob(files_str):
                        # for f in files_l:
                            base_fname = os.path.basename(f)
                            logging.debug(f'download_csv_cb(): f={f}')
                            logging.debug(f'download_csv_cb(): base_fname={base_fname}')
                            # self.debug_tab.add_msg("   base_fname="+base_fname)
                            # myzip.write(f, os.path.basename(f))   # 2nd arg avoids full filename 
                            myzip.write(f, base_fname)   # 2nd arg avoids full filename 
                            # myzip.write(base_fname)   # 2nd arg avoids full filename 
                    self.p.start("exportfile csv.zip")
                    # self.debug_tab.add_msg("   lastly, os.system(exportfile csv.zip)")
                    # os.system("exportfile csv.zip")
                else:
                    logging.debug(f'download_csv_cb(): failed; self.p is not None')
                    pass
            except:
                # self.debug_tab.add_msg("   Error: exception occurred")
                # print("   download_csv_cb(): Error: exception occurred")
                logging.debug(f'download_csv_cb(): failed try: Unable to exportfile csv.zip')
                self.p = None


#------------------------------------------------------------
studio_app = None
def main():
    global studio_app
    # inputfile = ''
    config_file = None
    uq_flag = False   # --uq: File menu entry for UQ-PhysiCell databases
    uq_db = None      # --uq <database>: also open it at startup
    studio_flag = True
    model3D_flag = False
    tensor_flag = False
    rules_flag = True
    skip_validate_flag = False
    nanohub_flag = False
    galaxy_flag = False
    is_movable_flag = False
    pytest_flag = False
    biwt_flag = False
    pkpd_flag = False
    samples_flag = False
    try:
        parser = argparse.ArgumentParser(description='PhysiCell Studio.')

        parser.add_argument("-b ", "--bare", "--basic", help="no plotting, etc ", action="store_true")
        parser.add_argument("-3 ", "--three", "--3D", help="assume a 3D model", action="store_true")
        parser.add_argument("-t ", "--tensor",  help="for 3D ellipsoid cells", action="store_true")
        parser.add_argument("-x ", "--skip_validate", help="do not attempt to validate the config (.xml) file" , action="store_true")
        parser.add_argument("--nanohub", help="run as if on nanoHUB", action="store_true")
        parser.add_argument("--galaxy", help="run as if on Galaxy", action="store_true")
        # parser.add_argument("--is_movable", help="checkbox for mechanics is_movable", action="store_true")
        parser.add_argument("-c ", "--config", type=str, help="config file (.xml)")
        parser.add_argument("-e ", "--exec", type=str, help="executable model")
        parser.add_argument("--bioinf_import","--biwt", dest="biwt_flag", help="display bioinformatics walkthrough tab on ICs tab", action="store_true")
        parser.add_argument("--pkpd", help="display PK and PD tabs", action="store_true")
        parser.add_argument("--s","--samples", dest="samples_flag", help="menu for sample projects", action="store_true")
        parser.add_argument("-uq", "--uq", dest="uq_db", nargs="?", const="", default=None, type=str, metavar="DATABASE",
                            help="File menu entry to import a UQ-PhysiCell database (.db); with a database, also open it (requires -c)")

        if platform.system() == "Windows":
            exec_file = 'project.exe'
        else:
            exec_file = 'project'  # for template sample

        # args = parser.parse_args()
        args, unknown = parser.parse_known_args()
        # print("args=",args)
        # print("unknown=",unknown)
        if unknown:
            print("len(unknown)= ",len(unknown))
            print("Invalid argument(s): ",unknown)
            print("Use '--help' to see options.")
            sys.exit(-1)

        # print("-- continue after if unknown...")
        if args.three:
            logging.debug(f'studio.py: Assume a 3D model')
            model3D_flag = True
            # print("done with args.three")
        if args.tensor:
            logging.debug(f'studio.py: Assume tensors (e.g., ellipsoid 3D cells)')
            tensor_flag = True
        if args.bare:
            logging.debug(f'studio.py: bare model editing, no ICs,Run,Plot tabs')
            studio_flag = False
            model3D_flag = False
            # print("done with args.studio")
        if args.nanohub:
            logging.debug(f'studio.py: nanoHUB mode')
            nanohub_flag = True
        if args.galaxy:
            logging.debug(f'studio.py: Galaxy mode')
            galaxy_flag = True
        # if args.is_movable:
        #     is_movable_flag = True
        if args.skip_validate:
            logging.debug(f'studio.py: Do not validate the config file (.xml)')
            skip_validate_flag = True
        # print("args.config= ",args.config)
        if args.config:
            logging.debug(f'studio.py: config file is {args.config}')
            # sys.exit()
            config_file = args.config
            if (len(config_file) > 0) and Path(config_file).is_file():
                logging.debug(f'studio.py: open_as_cb():  filePath is valid')
                logging.debug(f'len(config_file) = {len(config_file)}')
                logging.debug(f'done with args.config')
            else:
                print(f'config_file is NOT valid: {args.config}')
                logging.error(f'config_file is NOT valid: {args.config}')
                sys.exit()
        if args.exec:
            logging.debug(f'exec pgm is {args.exec}')
            # sys.exit()
            exec_file = args.exec
            if (len(exec_file) > 0) and Path(exec_file).is_file():
                print("exec_file exists")
            else:
                print("exec_file is NOT valid: ", args.exec)
                sys.exit()
        if args.biwt_flag:
            biwt_flag = True
        if args.pkpd:
            pkpd_flag = True
        if args.samples_flag:
            samples_flag = True
        if args.uq_db is not None:
            uq_flag = True
            if args.uq_db:
                if not args.config:
                    print("--uq <database> requires -c (the model's config file)")
                    sys.exit(1)
                uq_db = os.path.abspath(args.uq_db)
    except:
        # print("Error parsing command line args.")
        sys.exit(-1)

    # fix the "missing" checkmarks when Paul does: ln -s ./studio/bin/studio.py pcs 
    if os.path.islink(__file__):
        print("studio.py:-------- __file__ is a symlink!!!")
        print("symlink = ",os.readlink(__file__))
        root = os.path.dirname(os.path.abspath(os.readlink(__file__)))
    else:
        root = os.path.dirname(os.path.abspath(__file__))

    # QDir.addSearchPath('themes', os.path.join(root, 'themes'))
    QtCore.QDir.addSearchPath('images', os.path.join(root, 'images'))

    studio_app = QApplication(sys.argv)

    icon_path = os.path.join(os.path.dirname(sys.modules[__name__].__file__), 'physicell_logo_200px.png')
    studio_app.setWindowIcon(QIcon(icon_path))
    # studio_app.setApplicationName("Randy's app")   # argh, doesn't work

    # print(f'QStyleFactory.keys() = {QStyleFactory.keys()}')   # ['macintosh', 'Windows', 'Fusion']
    studio_app.setStyle(QStyleFactory.create("Fusion"))  # ensures QSS rules (e.g. menu separators) are honoured on macOS

    # Use a palette to help force light-mode (not dark) style
    # Not all seem to be used, but beware/test(!) if changed.
    palette = QPalette()
    rgb = 236
    palette.setColor(QPalette.Window, QColor(rgb, rgb, rgb))
    palette.setColor(QPalette.WindowText, Qt.black)

    palette.setColor(QPalette.Base, QColor(25, 25, 25))
    palette.setColor(QPalette.AlternateBase, QColor(53, 53, 53))
    rgb = 100
    palette.setColor(QPalette.Base, QColor(rgb, rgb, rgb))
    palette.setColor(QPalette.AlternateBase, QColor(rgb, rgb, rgb))

    palette.setColor(QPalette.ToolTipBase, Qt.black)
    palette.setColor(QPalette.ToolTipText, Qt.white)

    palette.setColor(QPalette.Base, Qt.white)
    palette.setColor(QPalette.Text, Qt.black)

    palette.setColor(QPalette.Button, QColor(255, 255, 255))  # white: affects tree widget header and table headers

    palette.setColor(QPalette.ButtonText, Qt.black)  # e.g., header for tree widget too?!

    palette.setColor(QPalette.BrightText, Qt.red)
    palette.setColor(QPalette.Link, QColor(42, 130, 218))
    palette.setColor(QPalette.Highlight, QColor(236, 236, 236))   # background when user tabs through QLineEdits
    palette.setColor(QPalette.Highlight, QColor(210, 210, 210))   # background when user tabs through QLineEdits
    palette.setColor(QPalette.HighlightedText, Qt.black)

    studio_app.setPalette(palette)

        # "QMenu::separator { height: 1px; background: #808080; margin: 2px 8px; }"
    studio_app.setStyleSheet(
        "QLineEdit { background-color: white }"
        "QMenu::separator { height: 9px; background: black; margin: 4px 8px; }"
    )


    rules_flag = True
    if rules_flag:
        try:
            from rules_tab import Rules
        except ImportError as ie:
            print("importerror ",ie)
            traceback.print_exc()
        except:
            rules_flag = False
            traceback.print_exc()
            # for line in traceback.format_stack():
            #     print(line.strip())
            sys.exit(1)
            # print("Warning: Rules module not found.\n")

    ex = PhysiCellXMLCreator(config_file, studio_flag, skip_validate_flag, rules_flag, model3D_flag, tensor_flag, exec_file, nanohub_flag, galaxy_flag, is_movable_flag, pytest_flag, biwt_flag, samples_flag, pkpd_flag, uq_flag)
    # print("size=",ex.size())

    # -- Insanity. Trying/failing to force the proper display of (default) checkboxes
    # ex.config_tab.config_params.update()  # attempt to refresh, to show checkboxes!
    # ex.config_tab.scroll.update()  # attempt to refresh, to show checkboxes!
    # ex.config_tab.repaint()  # attempt to refresh, to show checkboxes!
    # ex.tabWidget.repaint()  # Config (default)
    # ex.repaint()  # Config (default)

    ex.show()
    if uq_db:
        QtCore.QTimer.singleShot(0, lambda: open_database_at_startup(ex, uq_db))

    # -- Insanity. Just trying to refresh the initial Config tab so the checkboxes will render properly :/
    # ex.config_tab.update()  # attempt to refresh, to show checkboxes!
    # ex.config_tab.repaint()  # attempt to refresh, to show checkboxes!
    # ex.resize(xblah,yblah)
    # ex.update()
    # ex.repaint()
    # ex.show()
    # print("size 2=",ex.size())

    # startup_notice()
    sys.exit(studio_app.exec_())
    # studio_app.quit()
	
if __name__ == '__main__':
    # logging.basicConfig(filename='studio.log', filemode='w', format='%(name)s - %(levelname)s - %(message)s')
    # logging.basicConfig(filename="studio_debug.log", level=logging.INFO)
    logfile = "studio_debug.log"
    logging.basicConfig(filename=logfile, level=logging.DEBUG, filemode='w',)
    # logging.basicConfig(filename=logfile, level=logging.ERROR, filemode='w',)

    # # trying/failing to change name on icon in Mac Dock from "pythonx.y" to something else (including .xml name)
    # if sys.platform.startswith('darwin'):
    #     try:
    #         from Foundation import NSBundle
    #         bundle = NSBundle.mainBundle()
    #         print("\n\n ------------ studio.py:   bundle= ",bundle)
    #         if bundle:
    #             app_name = os.path.splitext(os.path.basename(sys.argv[0]))[0]
    #             print("------------ studio.py:   app_name= ",app_name)
    #             app_info = bundle.localizedInfoDictionary() or bundle.infoDictionary()
    #             print("\n\n ------------ studio.py:   app_info= ",app_info)
    #             if app_info:
    #                 app_info['CFBundleName'] = app_name
    #     except ImportError:
    #         pass

    main()