"""
vis_tab.py - provide visualization on Plot tab. Cells can be plotted on top of substrates/signals.

Authors:
Randy Heiland (heiland@iu.edu),
Daniel Bergman, Vincent Noel, Heber Rocha, Marco Ruscone,
Dr. Paul Macklin (macklinp@iu.edu)
Rf. Credits.md
"""

# import traceback
import sys
import os
import time
# import inspect
import xml.etree.ElementTree as ET  # https://docs.python.org/2/library/xml.etree.elementtree.html
from pathlib import Path

from vis_base import VisBase
from matplotlib.colors import BoundaryNorm
from matplotlib.ticker import MaxNLocator
from matplotlib.collections import LineCollection
from matplotlib.patches import Circle, Ellipse, Rectangle, Polygon
from matplotlib.collections import PatchCollection
import matplotlib.colors as mplc
import cmaps
from mpl_toolkits.axes_grid1.axes_divider import make_axes_locatable
from matplotlib import gridspec
from collections import deque
import glob
import csv
import pandas

from PyQt5 import QtCore, QtGui
from PyQt5.QtWidgets import QFrame,QWidget,QCheckBox,QComboBox,QVBoxLayout,QLabel,QMessageBox,QPushButton
from PyQt5.QtSvg import QSvgWidget
from PyQt5.QtGui import QPainter
from PyQt5.QtCore import QRectF, Qt
locale_en_US = QtCore.QLocale(QtCore.QLocale.English, QtCore.QLocale.UnitedStates)

import numpy as np
import scipy.io
from pyMCDS_cells import pyMCDS_cells 
from pyMCDS import pyMCDS, get_frame_loader, frame_microenv_matrix
import matplotlib
matplotlib.use('Qt5Agg')
import matplotlib.pyplot as plt
import logging
from mpl_toolkits.axes_grid1 import make_axes_locatable

logging.getLogger("matplotlib.font_manager").setLevel(logging.WARNING)

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg

#-----------------------------
#   Floating angle wheel window
class GradientAngleWheelWindow(QWidget):
    def __init__(self, title, vis_parent=None):
        super().__init__(None)
        self.vis_parent = vis_parent
        self.setWindowFlag(Qt.Window, True)
        self.setWindowTitle(title)
        self.setMinimumSize(360, 360)

        self.figure = plt.figure(figsize=(3.8, 3.8), dpi=120)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.ax = self.figure.add_subplot(111)

        self.layout = QVBoxLayout()
        self.layout.addWidget(self.canvas)
        self.setLayout(self.layout)
        self.draw_wheel(title)

    def draw_wheel(self, title):
        self.ax.cla()

        theta = np.linspace(0.0, 2.0 * np.pi, 361)
        radius = np.array([0.65, 1.0])
        theta_grid, radius_grid = np.meshgrid(theta, radius)
        x_grid = radius_grid * np.cos(theta_grid)
        y_grid = radius_grid * np.sin(theta_grid)

        self.ax.pcolormesh(x_grid, y_grid, theta_grid, shading='auto', cmap='twilight', vmin=0.0, vmax=2.0 * np.pi)
        self.ax.add_patch(Circle((0.0, 0.0), 0.65, facecolor='white', edgecolor='none', zorder=3))
        self.ax.add_patch(Circle((0.0, 0.0), 1.0, fill=False, edgecolor='black', linewidth=0.8, zorder=4))
        self.ax.set_aspect('equal')
        self.ax.set_xlim(-1.15, 1.15)
        self.ax.set_ylim(-1.15, 1.15)
        self.ax.set_xticks([])
        self.ax.set_yticks([])
        self.ax.set_title(title, fontsize=12, pad=20)
        self.ax.text(1.20, 0.0, "0", ha='left', va='center', fontsize=10)
        self.ax.text(0.0, 1.14, "pi/2", ha='center', va='bottom', fontsize=10)
        self.ax.text(-1.20, 0.0, "pi", ha='right', va='center', fontsize=10)
        self.ax.text(0.0, -1.20, "3pi/2", ha='center', va='top', fontsize=10)
        self.figure.tight_layout(pad=1.4)
        self.canvas.draw()

    def closeEvent(self, event):
        if self.vis_parent is not None and getattr(self.vis_parent, 'substrate_grad_angle_window', None) is self:
            self.vis_parent.substrate_grad_angle_window = None
        super().closeEvent(event)

#---------------------------------------------------------------
class Vis(VisBase, QWidget):

    def __init__(self, studio_flag, rules_flag, nanohub_flag, config_tab, microenv_tab, celldef_tab, user_params_tab, rules_tab, ics_tab, run_tab, model3D_flag, tensor_flag, ecm_flag, galaxy_flag):

        super(Vis,self).__init__(studio_flag=studio_flag, rules_flag=rules_flag,  nanohub_flag=nanohub_flag, config_tab=config_tab, microenv_tab=microenv_tab, celldef_tab=celldef_tab, user_params_tab=user_params_tab, rules_tab=rules_tab, ics_tab=ics_tab, run_tab=run_tab, model3D_flag=model3D_flag,tensor_flag=tensor_flag, ecm_flag=ecm_flag, galaxy_flag=galaxy_flag)

        self.figure = None

        self.circle_radius = 100  # will be set in run_tab.py using the .xml
        self.mech_voxel_size = 30

        self.bgcolor = [1,1,1,1]  # all 1.0 for white 

        self.celltype_name = []
        self.celltype_color = []
        self.discrete_variable = None

        self.animating_flag = False

        self.xml_root = None
        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self.play_plot_cb)

        self.fix_cmap_flag = False
        self.cell_edge = True
        self.cell_fill = True
        self.cell_line_width = 0.5
        self.cell_line_width2 = 0.8
        self.cell_alpha = 0.5

        self.num_contours = 50
        self.shading_choice = 'gouraud'  # 'auto'(was 'flat') vs. 'gouraud' (smooth)

        self.fontsize = 7
        self.cbar_label_fontsize = 10   # for the "title" of the colorbars
        self.title_fontsize = 10

        self.plot_cells_svg = True

        self.cell_scalars_l = []

        self.field_index = 4  # substrate (0th -> 4 in the .mat)
        self.substrate_name = None

        self.plot_xmin = None
        self.plot_xmax = None
        self.plot_ymin = None
        self.plot_ymax = None

        self.axes_x_center = 0
        self.axes_y_center = 0
        self.axes_x_radius = 100
        self.axes_y_radius = 100

        self.use_defaults = True
        self.title_str = ""

        self.show_plot_range = False

        self.physiboss_node_dict = {}
        
        self.reset_model_flag = True
        self.x_range = self.xmax - self.xmin

        self.y_range = self.ymax - self.ymin

        self.aspect_ratio = 0.7

        self.view_aspect_square = True

        self.show_voxel_grid = False
        self.show_mechanics_grid = False
        self.show_vectors = False

        self.show_edge = True
        self.show_nucleus = False
        self.alpha = 0.7

        self.show_fibres = self.fibres_checked_flag

        basic_length = 12.0
        self.figsize_width_substrate = 15.0  # allow extra for colormap(s)
        self.figsize_height_substrate = basic_length

        self.cax1 = None
        self.cax2 = None
        self.cax_hist = None
        self.substrate_grad_angle_window = None

        self.figsize_width_2Dplot = basic_length
        self.figsize_height_2Dplot = basic_length

        self.figsize_width_svg = basic_length
        self.figsize_height_svg = basic_length


        # stop the insanity!
        self.output_dir = "."   # for nanoHUB  (overwritten in studio.py, based on config_tab)

        #-------------------------------------------
        label_width = 110
        value_width = 60
        label_height = 20
        units_width = 70

        self.stylesheet = """ 
            QPushButton{ border: 1px solid; border-color: rgb(145, 200, 145); border-radius: 1px;  background-color: lightgreen; color: black; width: 64px; padding-right: 8px; padding-left: 8px; padding-top: 3px; padding-bottom: 3px; } 
            QPushButton:hover { border: 1px solid; border-radius: 3px; border-color: rgb(33, 77, 115); } QPushButton:focus { outline-color: transparent; border: 2px solid; border-color: rgb(151, 195, 243); } QPushButton:pressed{ background-color: rgb(145, 255, 145); } 
            QPushButton:disabled { color: black; border-color: grey; background-color: rgb(199,199,199); }

            """

        # Need to have the substrates_combobox before doing create_figure!
        self.canvas = None
        self.create_figure()
        self.scroll_plot.setWidget(self.plot_container) # for an embedded Plot window (not floating)


    #--------------------------------------
    def write_cells_csv_cb(self):
        print("vis_tab.py: write_cells_csv_cb")

        xml_file_root = "output%08d.xml" % self.current_frame
        xml_file = os.path.join(self.output_dir, xml_file_root)
        # xml_file = os.path.join("tmpdir", xml_file_root)  # temporary hack

        if not Path(xml_file).is_file():
            print("ERROR: file not found",xml_file)
            return

        mcds = pyMCDS(xml_file_root, self.output_dir, microenv=False, graph=False, verbose=False)
        # total_min = mcds.get_time()  # warning: can return float that's epsilon from integer value
    
        xvals = mcds.get_cell_df()['position_x']
        yvals = mcds.get_cell_df()['position_y']
        cell_types = mcds.get_cell_df()["cell_type"]
        self.get_cell_types_from_config()
        csv_file = open("snap.csv", "w")
        csv_file.write("x,y,z,type,volume,cycle entry,custom:GFP,custom:sample\n")
        try:
            for xv, yv, ct in zip(xvals, yvals, cell_types):  # DON'T do sequential idx
                csv_file.write(f'{xv},{yv},0.0,{self.celltype_name[int(ct)]}\n')
        except:
            print("\nvis_tab.py:-------- Error writing snap.csv file")
        csv_file.close()

    #--------------------------------------
    def update_roi_cb(self):
        self.plot_xmin = self.axes_x_center - self.axes_x_radius
        self.plot_xmax = self.axes_x_center + self.axes_x_radius

        self.plot_ymin = self.axes_y_center - self.axes_y_radius
        self.plot_ymax = self.axes_y_center + self.axes_y_radius
        self.update_plots()

    #--------------------------------------
    def clear_plot(self):
        self.ax0.cla()
        self.canvas.update()
        self.canvas.draw()
        self.frame_count.setText('0')

    # Dependent on 2D/3D
    def update_plots(self):
        self.ax0.cla()
        self.frame_cells_df = None  # set by plot_cell_scalar for this frame
        if self.substrates_checked_flag:  # do first so cells are plotted on top
            self.plot_substrate(self.current_frame)
        
        if self.graph_display_type != 'NONE':
            self.build_attachments(self.current_frame)
        
        if self.cells_checked_flag:
            if self.plot_cells_svg:
                self.plot_svg(self.current_frame)
            elif self.physiboss_vis_flag:
                self.plot_cell_physiboss(self.current_frame)
            else:
                self.plot_cell_scalar(self.current_frame)

            if self.graph_display_type != 'NONE':
                # reuse the cells df already loaded by plot_cell_scalar (if any) instead of re-parsing the frame
                df_cells = self.frame_cells_df if self.frame_cells_df is not None else self.get_current_cells_df()
                if df_cells is not None:
                    self.plot_attachments(df_cells['position_x'], df_cells['position_y'])

        # show grid(s), but only if Cells or Substrates checked?
        if self.show_voxel_grid:
            self.plot_voxel_grid()
        if self.show_mechanics_grid:
            self.plot_mechanics_grid()

        self.called_from_update = True
        self.frame_count.setText(str(self.current_frame))
        self.called_from_update = False

        self.canvas.update()
        self.canvas.draw()

        if self.save_frame:
            self.frame_ind += 1
            frame_file = os.path.join(self.output_dir, f"frame{self.frame_ind:04d}{self.save_frame_filetype}")
            print("---->  ", frame_file)
            self.figure.savefig(frame_file)

    def get_mcds_cells_df(self, mcds):
        try:
            df_all_cells = mcds.get_cell_df()
        except:
            return
        if self.celltype_filter:
            return df_all_cells.loc[ df_all_cells['cell_type'].isin(self.celltype_filter) ]
        else:
            return df_all_cells

    def get_current_cells_df(self):
        xml_file_root = "output%08d.xml" % self.current_frame
        xml_file = os.path.join(self.output_dir, xml_file_root)
        if not Path(xml_file).is_file():
            print("ERROR: file not found", xml_file)
            return None
        mcds = pyMCDS(xml_file_root, self.output_dir, microenv=False, graph=False, verbose=False)
        return self.get_mcds_cells_df(mcds)

    #------------------------------
    # Depends on 2D/3D
    def create_figure(self):
        if self.figure is not None:
            print("              self.figure is None, so return!")
            return
        self.figure = plt.figure()
        self.gs = gridspec.GridSpec(2,2, height_ratios=[20,1], width_ratios=[20,1]) # top row is [plot, substrate colorbar]; bottom row is [cells colorbar, nothing]
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setStyleSheet("background-color:transparent;")
        self.plot_container = QWidget()
        self.plot_layout = QVBoxLayout()
        self.plot_layout.addWidget(self.canvas)
        self.show_gradient_angle_wheel_button = QPushButton("Show color wheel")
        self.show_gradient_angle_wheel_button.setVisible(False)
        self.show_gradient_angle_wheel_button.setEnabled(False)
        self.show_gradient_angle_wheel_button.setFixedWidth(160)
        self.show_gradient_angle_wheel_button.clicked.connect(self.show_gradient_angle_window)
        self.plot_layout.addWidget(self.show_gradient_angle_wheel_button, alignment=Qt.AlignHCenter)
        self.plot_container.setLayout(self.plot_layout)

        # Adding one subplot for image
        self.ax0 = self.figure.add_subplot(self.gs[0,0], adjustable='box')
        
        self.reset_model()

    def build_attachments(self, frame):
        if self.graph_display_type == 'neighbors':
            fname = "output%08d_cell_neighbor_graph.txt" % frame
        elif self.graph_display_type == 'attachments':
                fname = "output%08d_attached_cells_graph.txt" % frame
        elif self.graph_display_type == 'spring attachments':
            fname = "output%08d_spring_attached_cells_graph.txt" % frame
        else:
            print("vis_tab.py: build_attachments(): ERROR: graph_display_type not set to neighbors, attachments, or spring attachments")
            return
        path = os.path.join(self.output_dir, fname)
        self.attachments = set()

        if Path(path).is_file():
            with open(path, 'r') as attachments_file:
                for line in attachments_file.readlines()[1:]:
                    cell, atts = line.split(":")
                    if len(atts.strip()) > 0:
                        for att in atts.split(","):
                            self.attachments.add(tuple(sorted([int(cell), int(att.strip())])))

    def plot_attachments(self, xvals, yvals):
        # Draw all edges as a single LineCollection (one artist) rather than one ax.plot() per edge,
        # which creates thousands of Line2D artists and makes rendering very slow.
        if not self.attachments:
            return
        edges = np.array(list(self.attachments), dtype=np.int64)
        # attachments/neighbors come from the raw graph file and include every cell, regardless of
        # the cell-type filter; drop edges whose cells were filtered out of the cells df.
        keep = np.isin(edges[:, 0], xvals.index.values) & np.isin(edges[:, 1], xvals.index.values)
        edges = edges[keep]
        if len(edges) == 0:
            return
        x1 = xvals.loc[edges[:, 0]].to_numpy(); y1 = yvals.loc[edges[:, 0]].to_numpy()
        x2 = xvals.loc[edges[:, 1]].to_numpy(); y2 = yvals.loc[edges[:, 1]].to_numpy()
        segments = np.stack([np.column_stack([x1, y1]), np.column_stack([x2, y2])], axis=1)
        self.ax0.add_collection(LineCollection(segments, colors='k', linewidths=0.5))

    #------------------------------------------------------------
    # not currently used, but maybe useful
    def plot_vecs(self):
        fname = "output%08d.xml" % self.current_frame
        try:
            mcds = pyMCDS_cells(fname, self.output_dir)

            xpos = mcds.data['discrete_cells']['position_x']
            ypos = mcds.data['discrete_cells']['position_y']

            xvec = mcds.data['discrete_cells']['xvec']
            yvec = mcds.data['discrete_cells']['yvec']

            sfact = 30
            vlines = []
            for idx in range(len(xpos)):
                x0 = xpos[idx]
                y0 = ypos[idx]
                x1 = xpos[idx] + xvec[idx]*sfact
                y1 = ypos[idx] + yvec[idx]*sfact
                vlines.append( [(x0,y0), (x1,y1)] )
            self.line_collection = LineCollection(vlines, color="black", linewidths=0.5)
            self.ax0.add_collection(self.line_collection)
        except:
            print("plot_vecs(): ERROR")
            pass

    #------------------------------------------------------------
    # This is primarily used for debugging.
    def plot_voxel_grid(self):
        xs = np.arange(self.xmin,self.xmax+1,self.xdel)  # DON'T try to use np.linspace!
        ys = np.arange(self.ymin,self.ymax+1,self.ydel)
        hlines = np.column_stack(np.broadcast_arrays(xs[0], ys, xs[-1], ys))
        vlines = np.column_stack(np.broadcast_arrays(xs, ys[0], xs, ys[-1]))
        grid_lines = np.concatenate([hlines, vlines]).reshape(-1, 2, 2)
        line_collection = LineCollection(grid_lines, color="gray", linewidths=0.5)
        self.ax0.add_collection(line_collection)

    #------------------------------------------------------------
    def plot_mechanics_grid(self):
        xs = np.arange(self.xmin,self.xmax+1,self.mech_voxel_size)  # DON'T try to use np.linspace!
        ys = np.arange(self.ymin,self.ymax+1,self.mech_voxel_size)
        hlines = np.column_stack(np.broadcast_arrays(xs[0], ys, xs[-1], ys))
        vlines = np.column_stack(np.broadcast_arrays(xs, ys[0], xs, ys[-1]))
        grid_lines = np.concatenate([hlines, vlines]).reshape(-1, 2, 2)
        line_collection = LineCollection(grid_lines, color="red", linewidths=0.7)
        self.ax0.add_collection(line_collection)

    #------------------------------------------------------------
    # def plot_svg(self, frame, rdel=''):
    def plot_svg(self, frame):
        fname = "snapshot%08d.svg" % frame
        full_fname = os.path.join(self.output_dir, fname)
        if not os.path.isfile(full_fname):
            # print("Once output files are generated, click the slider.")   
            print("vis_tab.py: plot_svg(): Warning: full_fname not found: ",full_fname)
            return

        if self.output_xmin is None:
            # No output has been read yet, e.g. during startup when populating the
            # substrates combobox replots before reset_model() has parsed
            # initial.xml. Without the domain that produced this .svg there is
            # nothing to map its coords into; reset_model() replots once it has one.
            return

        self.title_str = ""

        xlist = deque()
        ylist = deque()
        rlist = deque()
        rgba_list = deque()
        polys = deque()
        
        try:
            tree = ET.parse(full_fname)
        except:
            print("------ plot_svg(): error trying to parse ",full_fname)
            msgBox = QMessageBox()
            msgBox.setIcon(QMessageBox.Information)
            msg = "plot_svg(): error parsing "+full_fname+". You may have a partially written .svg file due to a canceled simulation."
            msgBox.setText(msg)
            msgBox.setStandardButtons(QMessageBox.Ok)
            msgBox.exec()
            return

        root = tree.getroot()
        numChildren = 0
        for child in root:
            if child.text and "Current time" in child.text:
                svals = child.text.split()
                # remove the ".00" on minutes
                self.title_str += svals[2] + " days, " + svals[4] + " hrs, " + svals[7][:-3] + " mins"

            if ('id' in child.attrib.keys()):
                tissue_parent = child
                break

        cells_parent = None
        for child in tissue_parent:
            if (child.attrib['id'] == 'cells'):
                cells_parent = child
                break
            numChildren += 1

        # PhysiCell freezes cells that wander out of the domain instead of removing
        # them, so a cell center just outside it is legitimate. Pad the domain by its
        # own width so the check below only rejects coords that could not be a cell
        # position at all, e.g. from a partially written .svg.
        x_pad = self.output_xmax - self.output_xmin
        y_pad = self.output_ymax - self.output_ymin

        num_cells = 0
        if self.celltype_filter:
            # if the list is not empty, filter the cells
            filtered_names = [self.cell_dict[str(k)] for k in self.celltype_filter]
            filter_out = lambda x: x.attrib['type'] not in filtered_names
        else:
            filter_out = lambda x: False # don't filter anything out

        for child in cells_parent:
            if filter_out(child):
                continue

            # Fibres (PhysiMeSS) are drawn in the SVG as <line> elements, cells as <circle>s.
            # Detect fibres by that, not by cell type name, since names vary (e.g., "fibre_horizontal").
            is_fibre = any(elm.tag.endswith('line') for elm in child) \
                or child.attrib.get('type') in ["ecm", "fiber", "fibre", "matrix", "rod"]
            if self.show_fibres and is_fibre:

                    for line in child:
                        if not line.tag.endswith('line'):
                            continue
                        x1 = float(line.attrib['x1'])
                        x1 = x1/self.x_range * self.x_range + self.xmin
                        x2 = float(line.attrib['x2'])
                        x2 = x2/self.x_range * self.x_range + self.xmin
                        y1 = float(line.attrib['y1'])
                        y1 = y1/self.y_range * self.y_range + self.ymin
                        y2 = float(line.attrib['y2'])
                        y2 = y2/self.y_range * self.y_range + self.ymin

                        p1 = np.array([x1, y1])
                        p2 = np.array([x2, y2])
                        d = p2 - p1
                        radians = np.arctan2(d[1], d[0]) - np.pi/2
                        w = float(line.attrib['stroke-width'])
                        c = line.attrib['stroke']
                        
                        x0_ = x1 + (w*np.cos(radians)/2)
                        y0_ = y1 + (w*np.sin(radians)/2)
                        x1_ = x1 - (w*np.cos(radians)/2)
                        y1_ = y1 - (w*np.sin(radians)/2)
                        
                        x2_ = x2 + (w*np.cos(radians)/2)
                        y2_ = y2 + (w*np.sin(radians)/2)
                        x3_ = x2 - (w*np.cos(radians)/2)
                        y3_ = y2 - (w*np.sin(radians)/2)
                        
                        polys.append((np.array([(x0_, y0_), (x1_, y1_), (x3_, y3_), (x2_, y2_), ]), c))
            else:
                for circle in child:  # two circles in each child: outer + nucleus
                    try:
                        xval = float(circle.attrib['cx'])
                    except:
                        continue

                    # map SVG coords into the domain that produced them
                    xval += self.output_xmin

                    s = circle.attrib['fill']
                    if( s[0:4] == "rgba" ):
                        # background = bgcolor[0] * 255.0; # coudl also be 255.0 for white
                        rgba_float =list(map(float,s[5:-1].split(",")))
                        r = rgba_float[0]
                        g = rgba_float[1]
                        b = rgba_float[2]                    
                        alpha = rgba_float[3]
                        alpha *= 2.0; # cell_alpha_toggle
                        if( alpha > 1.0 ):
                            alpha = 1.0
                        rgba = [1,1,1,alpha]
                        rgba[0:3] = [ np.round(r), np.round(g), np.round(b) ]
                        rgba[0:3] = [x / 255. for x in rgba[0:3] ]  
                    elif (s[0:3] == "rgb"):  # if an rgb string, e.g. "rgb(175,175,80)" 
                        rgba = [1,1,1,1.0]
                        rgba[0:3] = list(map(int, s[4:-1].split(",")))  
                        rgba[0:3] = [x / 255. for x in rgba[0:3] ]
                    else:     # otherwise, must be a color name
                        rgb_tuple = mplc.to_rgb(mplc.cnames[s])  # a tuple
                        rgba = [1,1,1,1.0]
                        rgba[0:3] = [x for x in rgb_tuple]

                    # test for bogus x,y locations
                    if (xval < self.output_xmin - x_pad) or (xval > self.output_xmax + x_pad):
                        print("bogus xval=", xval)
                        break
                    yval = float(circle.attrib['cy'])
                    yval += self.output_ymin
                    if (yval < self.output_ymin - y_pad) or (yval > self.output_ymax + y_pad):
                        print("bogus yval=", yval)
                        break

                    rval = float(circle.attrib['r'])
                    xlist.append(xval)
                    ylist.append(yval)
                    rlist.append(rval)
                    rgba_list.append(rgba)

                    # For .svg files with cells that *have* a nucleus, there will be a 2nd
                    if (not self.show_nucleus):
                        break

            num_cells += 1

        xvals = np.array(xlist)
        yvals = np.array(ylist)
        rvals = np.array(rlist)
        rgbas = np.array(rgba_list)

        self.title_str += " (" + str(num_cells) + " agents)"
        self.ax0.set_title(self.title_str, fontsize=self.title_fontsize)

        self.ax0.set_xlim(self.plot_xmin, self.plot_xmax)
        self.ax0.set_ylim(self.plot_ymin, self.plot_ymax)

        self.ax0.tick_params(labelsize=self.fontsize)

        self.ax0.set_facecolor(self.bgcolor)

        if (self.cell_fill):
            if (self.cell_edge):
                try:
                    self.circles(xvals,yvals, s=rvals, color=rgbas,  edgecolor='black', linewidth=self.cell_line_width)
                except (ValueError):
                    pass
            else:
                self.circles(xvals,yvals, s=rvals, color=rgbas )
        else:  # transparent cells, but with (thicker) edges
            self.circles(xvals,yvals, s=rvals, color=(1,1,1,0),  edgecolor=rgbas, linewidth=self.cell_line_width2) 

        if self.show_fibres:
            self.polygons(polys=polys)

        if self.view_aspect_square:
            self.ax0.set_aspect('equal')
        else:
            self.ax0.set_aspect('auto')
    
    #-----------------------------------------------------
    def plot_cell_physiboss(self, frame):
        
        xml_file_root = "output%08d.xml" % frame
        xml_file = os.path.join(self.output_dir, xml_file_root)
        
        if not Path(xml_file).is_file():
            print("vis_tab.py: plot_cell_physiboss(): error file not found ",xml_file)
            return

        mcds = pyMCDS(xml_file_root, self.output_dir, microenv=False, graph=False, verbose=False)
        total_min = mcds.get_time()
        
        try:
            cell_types = mcds.get_cell_df()["cell_type"]
            if (cell_types.index.duplicated().any()):
                print("Warning: duplicated cell IDs found in ", xml_file_root, "; using first instance.")
                cell_types = cell_types.groupby(cell_types.index).first()
        except:
            print("vis_tab.py: plot_cell_physiboss(): error performing mcds.get_cell_df()['cell_type']")
            return
        
        physiboss_state_file = os.path.join(self.output_dir, "output%08d_boolean_intracellular.csv" % frame)
        
        if not Path(physiboss_state_file).is_file():
            
            physiboss_state_file = os.path.join(self.output_dir, "states_%08d.csv" % frame)
            
            if not Path(physiboss_state_file).is_file():
                print("vis_tab.py: plot_cell_physiboss(): error file not found ",physiboss_state_file)
                return
        
        cell_scalar = {id: 9 for id in mcds.get_cell_df().index}
        
        name_cellline = list(self.physiboss_node_dict.keys())[self.physiboss_selected_cell_line]
        id_cellline = list(self.celldef_tab.param_d.keys()).index(name_cellline)
        
        with open(physiboss_state_file, newline='') as csvfile:
            states_reader = csv.reader(csvfile, delimiter=',')
                
            for row in states_reader:
                if row[0] != 'ID':
                    ID = int(row[0])
                    if cell_types[ID] == id_cellline:
                        nodes = row[1].split(" -- ")             

                        if self.physiboss_selected_node in nodes:
                            cell_scalar.update({ID: 2})      
                        else:
                            cell_scalar.update({ID: 0})
                    else:
                        cell_scalar.update({ID: 9})
                        
        cell_scalar = pandas.Series(cell_scalar)
            
        # To plot green/red/grey cells, we use a qualitative cell map called Set1
        cbar_name = "Set1"
        vmin = 0
        vmax = 9
        
        num_cells = len(cell_scalar)
        cell_vol = mcds.get_cell_df()['total_volume']
        
        four_thirds_pi =  4.188790204786391
        cell_radii = np.divide(cell_vol, four_thirds_pi)
        cell_radii = np.power(cell_radii, 0.333333333333333333333333333333333333333)

        xvals = mcds.get_cell_df()['position_x']
        yvals = mcds.get_cell_df()['position_y']

        mins = total_min
        hrs = int(mins/60)
        days = int(hrs/24)
        self.title_str = '%d days, %d hrs, %d mins' % (days, hrs-days*24, mins-hrs*60)
        self.title_str += " (" + str(num_cells) + " agents)"

        if (self.cell_edge):
            try:
                cell_plot = self.circles(xvals,yvals, s=cell_radii, c=cell_scalar, edgecolor='black', linewidth=self.cell_line_width, cmap=cbar_name, vmin=vmin, vmax=vmax)
            except (ValueError):
                print("\n------ ERROR: Exception from circles with edges\n")
                pass
        else:
            cell_plot = self.circles(xvals,yvals, s=cell_radii, c=cell_scalar, cmap=cbar_name, vmin=vmin, vmax=vmax)

        # (attachment edges are drawn once in update_plots)

        if self.cax2:
            self.remove_cells_cbar_axes()

        self.ax0.set_title(self.title_str, fontsize=self.title_fontsize)
        self.ax0.set_xlim(self.plot_xmin, self.plot_xmax)
        self.ax0.set_ylim(self.plot_ymin, self.plot_ymax)

        if self.view_aspect_square:
            self.ax0.set_aspect('equal')
        else:
            self.ax0.set_aspect('auto')
        
        names_observed = ["Active", "Inactive", "Other cell type"]
        boolean_colors = ["green", "red", "grey"]
        
        # Creating empty plots to add the legend
        lp = lambda i: self.ax0.plot([],color=boolean_colors[i], ms=np.sqrt(81), mec="none",
                                label="Feature {:g}".format(i), ls="", marker="o")[0]
        handles = [lp(i) for i in range(3)]
        try: # cautionary for out of date mpl versions, e.g., nanoHUB
            self.ax0.legend(handles=handles,labels=names_observed, loc='upper center', bbox_to_anchor=(0.5, -0.15),ncols=4)
        except:
            pass
    
    def plot_cell_scalar(self, frame):
        if self.disable_cell_scalar_cb:
            # print("\n--------- vis_tab.py: plot_cell_scalar()... just return due to self.disable_cell_scalar_cb == False --------")
            return
            
        xml_file_root = "output%08d.xml" % frame
        xml_file = os.path.join(self.output_dir, xml_file_root)
        cell_scalar_humanreadable_name = self.cell_scalar_combobox.currentText()
        if cell_scalar_humanreadable_name in self.cell_scalar_human2mcds_dict.keys():
            cell_scalar_mcds_name = self.cell_scalar_human2mcds_dict[cell_scalar_humanreadable_name]
        else:
            cell_scalar_mcds_name = cell_scalar_humanreadable_name
        cbar_name = self.cell_scalar_cbar_combobox.currentText()
        if not Path(xml_file).is_file():
            print("ERROR: file not found",xml_file)
            return

        mcds = pyMCDS(xml_file_root, self.output_dir, microenv=False, graph=False, verbose=False)
        df_cells = self.get_mcds_cells_df(mcds)
        self.frame_cells_df = df_cells  # reused by update_plots for drawing attachment edges
        total_min = mcds.get_time()  # warning: can return float that's epsilon from integer value

        try:
            cell_scalar = df_cells[cell_scalar_mcds_name]
        except:
            print("vis_tab.py: plot_cell_scalar(): error performing df_cells[cell_scalar_mcds_name]")
            msgBox = QMessageBox()
            msgBox.setIcon(QMessageBox.Information)
            msg = "plot_cell_scalar(): error from df_cells[" + cell_scalar_mcds_name + "]. You may be trying to use out-of-date scalars. Please reset the 'full list' or 'partial'."
            msgBox.setText(msg)
            msgBox.setStandardButtons(QMessageBox.Ok)
            msgBox.exec()
            # kill any animation ("Play" button) happening
            self.animating_flag = False
            self.play_button.setText("Play")
            self.timer.stop()

            return
                
        if self.fix_cells_cmap_flag:
            vmin = self.cells_cmin_value
            vmax = self.cells_cmax_value
        else:
            vmin = cell_scalar.min()
            vmax = cell_scalar.max()
            
        num_cells = len(cell_scalar)
        cell_vol = df_cells['total_volume']

        four_thirds_pi =  4.188790204786391
        cell_radii = np.divide(cell_vol, four_thirds_pi)
        cell_radii = np.power(cell_radii, 0.333333333333333333333333333333333333333)

        xvals = df_cells['position_x']
        yvals = df_cells['position_y']

        if cell_scalar_mcds_name in self.discrete_cell_scalars: 

            self.discrete_variable_observed = self.discrete_variable_observed.union(set([int(i) for i in np.unique(cell_scalar)]))

            if cell_scalar_mcds_name == "current_phase":   # and if "Fixed" range is checked
                self.discrete_variable = list(self.cycle_phases.keys())
                names_observed = [self.cycle_phases[i] for i in sorted(list(self.discrete_variable_observed)) if i in self.cycle_phases.keys()]

            elif cell_scalar_mcds_name == "cell_type":
                # I'm not sure I should be calling this every time. But I'm also not sure about the life cycle of celltype_name
                self.get_cell_types_from_config()
                self.discrete_variable = list(range(len(self.celltype_name)))
                names_observed = [self.celltype_name[i] for i in sorted(list(self.discrete_variable_observed)) if i < len(self.celltype_name)]
                
            elif cell_scalar_mcds_name == "cycle_model":
                self.discrete_variable = list(self.cycle_models.keys())
                names_observed = [self.cycle_models[i] for i in sorted(list(self.discrete_variable_observed)) if i in self.cycle_models.keys()]

            elif cell_scalar_mcds_name == "current_death_model":
                self.discrete_variable = [0,1]
                names_observed = ["phase #%d" % i for i in sorted(list(self.discrete_variable_observed)) if i in [0,1]]
            
            elif cell_scalar_mcds_name == "is_motile":
                self.discrete_variable = [0,1]
                names_observed = ["motile" if i == 1 else "stationnary" for i in sorted(list(self.discrete_variable_observed)) if i in [0,1]]
                
            elif cell_scalar_mcds_name == "dead":
                self.discrete_variable = [0,1]
                names_observed = ["dead" if i == 1 else "alive" for i in sorted(list(self.discrete_variable_observed)) if i in [0,1]]
            else:
                self.discrete_variable = [int(i) for i in list(set(cell_scalar))] # It's a set of possible value of the variable
                names_observed = [str(int(i)) for i in sorted(list(self.discrete_variable_observed))] 

        # if( discrete_variable ): # Generic way: if variable is discrete
            self.cell_scalar_cbar_combobox.setEnabled(False)
            from_list = matplotlib.colors.LinearSegmentedColormap.from_list
            self.discrete_variable.sort()
            if (len(self.discrete_variable) == 1): 
                cbar_name = from_list(None, cmaps.gray_gray[0:2], len(self.discrete_variable))  # annoying hack
            else: 
                try:
                    cbar_name = from_list(None, cmaps.paint_clist[0:len(self.discrete_variable)], len(self.discrete_variable))
                except:
                    return

            # usual categorical colormap on matplotlib has at max 20 colors (using colorcet the colormap glasbey_bw has n colors )
            # cbar_name = from_list(None, cc.glasbey_bw, len(self.discrete_variable))
            vmin = None
            vmax = None
            # Change the values between 0 and number of possible values
            for i, value in enumerate(self.discrete_variable):
                cell_scalar = cell_scalar.replace(value,i)
                # print("cell_scalar=",cell_scalar)
        else: 
            self.cell_scalar_cbar_combobox.setEnabled(True)
            self.discrete_variable = None
            self.discrete_variable_observed = set()
            
        mins = round(total_min)  # hack, assume we want integer mins
        hrs = int(mins/60)
        days = int(hrs/24)
        # print(f"mins={mins}, hrs={hrs}, days={days}")
        self.title_str = '%d days, %d hrs, %d mins' % (days, hrs-days*24, mins-hrs*60)
        # self.title_str = '%f mins' % (total_min)  # rwh: custom
        self.title_str += " (" + str(num_cells) + " agents)"

        axes_min = mcds.get_mesh()[0][0][0][0]
        axes_max = mcds.get_mesh()[0][0][-1][0]

        if (self.cell_fill):
            if (self.cell_edge):
                try:
                    cell_plot = self.circles(xvals,yvals, s=cell_radii, c=cell_scalar, edgecolor='black', linewidth=self.cell_line_width, cmap=cbar_name, vmin=vmin, vmax=vmax)
                except (ValueError):
                    print("\n------ ERROR: Exception from circles with edges\n")
                    pass
            else:
                cell_plot = self.circles(xvals,yvals, s=cell_radii, c=cell_scalar, cmap=cbar_name, vmin=vmin, vmax=vmax)

        else:  # semi-trransparent cell, but with (thicker) edge  (TODO: how to make totally transparent?)
            if (self.cell_edge):
                cell_plot = self.circles(xvals,yvals, s=cell_radii, c=cell_scalar, edgecolor='black', linewidth=self.cell_line_width2, cmap=cbar_name, vmin=vmin, vmax=vmax, alpha=self.cell_alpha)
            else:
                cell_plot = self.circles(xvals,yvals, s=cell_radii, c=cell_scalar, cmap=cbar_name, vmin=vmin, vmax=vmax, alpha=self.cell_alpha)

        if self.fibres_checked_flag:
            self.polygons(polys=polys)
        num_axes =  len(self.figure.axes)
    
        if( self.discrete_variable ): # Generic way: if variable is discrete
            # Then we don't need the cax2 (nor its histogram)
            if self.cax2 is not None:
                self.remove_cells_cbar_axes()
            # Coloring the cells as it used to be
            cell_plot.set_clim(vmin=-0.5,vmax=len(self.discrete_variable)-0.5) 
            
            # Creating empty plots to add the legend
            lp = lambda i: self.ax0.plot([],color=cmaps.paint_clist[i], ms=np.sqrt(81), mec="none",
                                    label="Feature {:g}".format(i), ls="", marker="o")[0]
            handles = [lp(self.discrete_variable.index(i)) for i in sorted(list(self.discrete_variable_observed)) if i in self.discrete_variable]
            try: # cautionary for out of date mpl versions, e.g., nanoHUB
                self.ax0.legend(handles=handles,title=cell_scalar_humanreadable_name, labels=names_observed, loc='upper center', bbox_to_anchor=(0.5, -0.15),ncols=4)
            except:
                pass

        else:   # Note: vis_tab_ecm.py seems to avoid any memory leak and with simpler code
            # If it's not there, we create it
            if self.cax2 is None:
                self.set_cells_cbar_row_height(self.cells_hist_flag)
                if self.cells_hist_flag:
                    # split the colorbar row: histogram on top, colorbar right below it (no gap)
                    sub_gs = self.gs[1,0].subgridspec(2, 1, height_ratios=[3,1], hspace=0)
                    self.cax_hist = self.figure.add_subplot(sub_gs[0])
                    self.cax2 = self.figure.add_subplot(sub_gs[1])
                else:
                    self.cax2 = self.figure.add_subplot(self.gs[1,0])
                self.cbar2 = None   # a new Axes needs its own Colorbar

            if self.cbar2 is None:
                self.cbar2 = self.figure.colorbar(cell_plot, ticks=None, cax=self.cax2, orientation="horizontal")
            else:
                # Never build a second Colorbar on a live cax2: each one chains itself onto the
                # previous via cax2._axes_locator and pins that frame's cell PatchCollection forever.
                # update_normal() picks up a new cmap and range just as well.
                self.cbar2.update_normal(cell_plot)

            self.cbar2.ax.set_xlabel(cell_scalar_humanreadable_name, fontsize=self.cbar_label_fontsize)
            self.cbar2.ax.tick_params(labelsize=self.fontsize)

            if self.cax_hist is not None:
                self.plot_cells_histogram(cell_scalar)

        self.ax0.set_title(self.title_str, fontsize=self.title_fontsize)
        self.ax0.set_xlim(self.plot_xmin, self.plot_xmax)
        self.ax0.set_ylim(self.plot_ymin, self.plot_ymax)

        if self.view_aspect_square:
            self.ax0.set_aspect('equal')
        else:
            self.ax0.set_aspect('auto')

    def plot_cells_histogram(self, cell_scalar, max_bins=50):
        # Histogram of the cells' scalar on cax_hist, sharing the x range (and colors) of the colorbar below it.
        ax = self.cax_hist
        ax.cla()
        xmin, xmax = self.cbar2.ax.get_xlim()   # = the colorbar's (vmin, vmax)
        vals = np.asarray(cell_scalar, dtype=float)
        vals = vals[np.isfinite(vals)]
        ymax = 0
        if vals.size > 0:
            # Sturges' rule on [cmin, cmax], capped. Do not use bins='auto': its Freedman-Diaconis width comes from
            # the IQR, which for skewed data (e.g. most values ~1e-10, a few at 1) gives billions of bins -> out of memory.
            nbins = int(min(max_bins, np.ceil(np.log2(vals.size)) + 1))
            edges = np.linspace(xmin, xmax, nbins + 1)
            counts, edges = np.histogram(vals, bins=edges)   # values outside [cmin, cmax] are not counted
            centers = 0.5 * (edges[:-1] + edges[1:])
            colors = self.cbar2.cmap(self.cbar2.norm(centers))
            ax.bar(centers, counts, width=np.diff(edges), color=colors, edgecolor='black', linewidth=0.3)
            ymax = counts.max()
        ax.set_xlim(xmin, xmax)
        ax.set_ylim(0, max(ymax, 1) * 1.05)
        ax.set_xticks([])
        ax.set_yticks([ymax] if ymax > 0 else [])   # only label the peak count (a "0" label would overlap the colorbar)
        ax.tick_params(axis='y', labelsize=self.fontsize)
        ax.spines['top'].set_visible(False)
        ax.spines['right'].set_visible(False)

    def _draw_gradient_angle_wheel(self):
        title = "gradient angle"
        if self.substrate_grad_angle_window is None:
            self.substrate_grad_angle_window = GradientAngleWheelWindow(title, vis_parent=self)
        else:
            self.substrate_grad_angle_window.setWindowTitle(title)
            self.substrate_grad_angle_window.draw_wheel(title)
        self.substrate_grad_angle_window.show()
        self.substrate_grad_angle_window.raise_()
        self.substrate_grad_angle_window.activateWindow()

    def _close_gradient_angle_wheel(self):
        if self.substrate_grad_angle_window is not None:
            try:
                self.substrate_grad_angle_window.close()
            except:
                pass
            self.substrate_grad_angle_window = None


    #------------------------------------------------------------
    def plot_substrate(self, frame):
        # f=1/0  # force segfault
        xml_file_root = "output%08d.xml" % frame
        xml_file = os.path.join(self.output_dir, xml_file_root)
        if not Path(xml_file).is_file():
            print("ERROR: file not found",xml_file)
            return

        cbar_name = self.substrates_cbar_combobox.currentText()

        tree = ET.parse(xml_file)
        root = tree.getroot()
        mins = float(root.find(".//current_time").text)
        hrs = int(mins/60)
        days = int(hrs/24)
        self.title_str = '%d days, %d hrs, %d mins' % (days,hrs-days*24, mins-hrs*60)

        if get_frame_loader(self.output_dir) is not None:   # output stored outside .mat files (uq_physicell.py)
            M = frame_microenv_matrix(xml_file_root, self.output_dir)
            if M is None or self.field_index >= M.shape[0]:
                print("vis_tab.py: no substrate data stored for", xml_file_root)
                return
        else:
            fname = "output%08d_microenvironment0.mat" % frame
            full_fname = os.path.join(self.output_dir, fname)
            if not Path(full_fname).is_file():
                print("ERROR: file not found",full_fname)
                return

            info_dict = {}
            scipy.io.loadmat(full_fname, info_dict)
            M = info_dict['multiscale_microenvironment']

        try:
            xgrid = M[0, :].reshape(self.numy, self.numx)
            ygrid = M[1, :].reshape(self.numy, self.numx)
        except:
            print("vis_tab.py: unable to reshape substrate array; return")
            return

        zvals = M[self.field_index,:].reshape(self.numy,self.numx)
        try:
            zvals = M[self.field_index,:].reshape(self.numy,self.numx)
        except:
            print("vis_tab.py:  zvals Exception; return")
            return

        if (self.substrate_grad or self.substrate_grad_angle):
            try:
                grad_y, grad_x = np.gradient(zvals, ygrid[:,0], xgrid[0,:])
                if self.substrate_grad_angle:
                    # Wrap angle field to [0, 2*pi) so the colorbar spans one full turn.
                    zvals = np.mod(np.arctan2(grad_y, grad_x), 2.0*np.pi)
                else:
                    zvals = np.sqrt(grad_x**2 + grad_y**2)
            except:
                print("vis_tab.py: unable to compute the substrate gradient.")

        plot_cmap = cbar_name
        if self.substrate_grad_angle:
            # Cyclic colormap for periodic angle values in [-pi, pi].
            plot_cmap = 'twilight'

        contour_ok = True

        if (self.contour_mesh):
            if self.substrate_grad_angle:
                try:
                    substrate_plot = self.ax0.pcolormesh(xgrid,ygrid, zvals, shading=self.shading_choice, cmap=plot_cmap, vmin=0.0, vmax=2.0*np.pi)
                except:
                    contour_ok = False
                    print('\nWARNING: exception while plotting gradient angle. Will not update plot.')
            elif (self.fix_cmap_flag):
                try:
                    substrate_plot = self.ax0.pcolormesh(xgrid,ygrid, zvals, shading=self.shading_choice, cmap=plot_cmap, vmin=self.cmin_value, vmax=self.cmax_value)
                except:
                    contour_ok = False
                    print('\nWARNING: exception with fixed colormap range. Will not update plot.')
            else:    
                try:
                    substrate_plot = self.ax0.pcolormesh(xgrid,ygrid, zvals, shading=self.shading_choice, cmap=plot_cmap) #, vmin=Z.min(), vmax=Z.max())
                except:
                    contour_ok = False
                    print('\nWARNING: exception with dynamic colormap range. Will not update plot.')

        if (self.contour_lines):
            if self.substrate_grad_angle:
                try:
                    levels = np.linspace(0.0, 2.0*np.pi, 9)
                    substrate_plot = self.ax0.contour(xgrid,ygrid,zvals, levels=levels, cmap=plot_cmap, vmin=0.0, vmax=2.0*np.pi)  # contour lines
                except:
                    print("vis_tab: No contour levels were found within the data range.")
                    return
            elif (self.fix_cmap_flag):
                try:
                    delstep = (self.cmax_value - self.cmin_value) / 8
                    levels = np.arange(self.cmin_value + delstep, self.cmax_value, delstep)
                    substrate_plot = self.ax0.contour(xgrid,ygrid,zvals, levels=levels, cmap=plot_cmap, vmin=self.cmin_value, vmax=self.cmax_value)  # contour lines
                except:
                    print("vis_tab: No contour levels were found within the data range.")
                    return
            else:    
                try:
                    substrate_plot = self.ax0.contour(xgrid,ygrid,zvals, cmap=plot_cmap)  # contour lines
                except:
                    print("vis_tab: No contour levels were found within the data range.")
                    return

        # in case we want to plot a "0.0" contour line
        # if self.field_index > 4:
        #     self.ax0.contour(xgrid, ygrid, M[self.field_index, :].reshape(self.numy,self.numx), [0.0], linewidths=0.5)

        num_axes =  len(self.figure.axes)
        if self.substrate_grad_angle:
            if self.cax1:
                try:
                    self.cax1.remove()
                except:
                    pass
                self.cax1 = None
        elif (self.substrate_grad):
            if self.cax1:
                try:
                    self.cax1.remove()
                except:
                    pass
                self.cax1 = None
            self.cax1 = self.figure.add_subplot(self.gs[0,1])
            try:
                self.cbar1 = self.figure.colorbar(substrate_plot, cax=self.cax1)
            except:
                print("vis_tab: No contour levels were found within the data range.")
                return
            self.cbar1.ax.tick_params(labelsize=self.fontsize)
            self.cbar1.set_label(self.substrate_name + " (gradient norm)", fontsize=self.cbar_label_fontsize)
        else:
            if self.cax1:
                try:
                    self.cax1.remove()  # replace/update the colorbar
                except:
                    pass
                self.cax1 = None
            self.cax1 = self.figure.add_subplot(self.gs[0,1])
            try:
                self.cbar1 = self.figure.colorbar(substrate_plot, cax=self.cax1)
            except:
                print("vis_tab: No contour levels were found within the data range.")
                return
            self.cbar1.ax.tick_params(labelsize=self.fontsize)
            self.cbar1.set_label(self.substrate_name, fontsize=self.cbar_label_fontsize)

        if not self.substrate_grad_angle:
            self.close_gradient_angle_window()

        self.ax0.set_title(self.title_str, fontsize=self.title_fontsize)
        self.ax0.set_xlim(self.plot_xmin, self.plot_xmax)
        self.ax0.set_ylim(self.plot_ymin, self.plot_ymax)

        if self.view_aspect_square:
            self.ax0.set_aspect('equal')
        else:
            self.ax0.set_aspect('auto')
