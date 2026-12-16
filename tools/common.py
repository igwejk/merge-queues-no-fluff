"""Shared look-and-feel for every generated asset (fonts, palette, output dir)."""
import os
import matplotlib
from PIL import ImageFont

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "assets")
os.makedirs(ASSETS, exist_ok=True)
_TTF = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")


def font(size, bold=False, mono=False):
    name = "DejaVuSansMono.ttf" if mono else ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
    return ImageFont.truetype(os.path.join(_TTF, name), size)


# GitHub Primer-inspired palette
BG = (255, 255, 255); FG = (31, 35, 40); MUTED = (89, 99, 110); LINE = (208, 215, 222); CARD = (246, 248, 250)
OK = (26, 127, 55); BAD = (207, 34, 46); ACC = (9, 105, 218); WARN = (154, 103, 0); GRAY = (140, 149, 159)
PURPLE = (130, 80, 223); ORANGE = (188, 76, 0); TEAL = (14, 124, 134); PINK = (191, 57, 137)
PAL = [ACC, PURPLE, ORANGE, TEAL, PINK, OK, WARN, (87, 96, 106)]
HEX = lambda c: "#%02x%02x%02x" % c
