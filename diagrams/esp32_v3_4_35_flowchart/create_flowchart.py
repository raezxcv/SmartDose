"""Create a two-page, print-ready ESP32 v3.4.35 flowchart.

The chart is based on SmartDose_Pi_Gateway.ino and does not access a device,
network, Firebase, or project credentials. Requires Pillow and Arial on Windows.
"""
from pathlib import Path
from math import atan2, cos, sin, pi
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent
W, H = 2480, 3508  # A4 at 300 dpi
INK = '#14212b'
MUTED = '#52616b'
BLUE = '#eaf3f8'
PANEL = '#f7f9fa'
WHITE = '#ffffff'
REGULAR = r'C:\Windows\Fonts\arial.ttf'
BOLD = r'C:\Windows\Fonts\arialbd.ttf'
F_TITLE = ImageFont.truetype(BOLD, 70)
F_SUB = ImageFont.truetype(REGULAR, 37)
F_NODE = ImageFont.truetype(REGULAR, 38)
F_NODE_BOLD = ImageFont.truetype(BOLD, 39)
F_SMALL = ImageFont.truetype(REGULAR, 31)
F_LABEL = ImageFont.truetype(BOLD, 30)
F_FOOT = ImageFont.truetype(REGULAR, 29)


def wrap(draw, text, font, width):
    lines = []
    for paragraph in text.split('\n'):
        words = paragraph.split()
        line = ''
        for word in words:
            candidate = f'{line} {word}'.strip()
            if line and draw.textbbox((0, 0), candidate, font=font)[2] > width:
                lines.append(line)
                line = word
            else:
                line = candidate
        lines.append(line)
    return lines


def centered(draw, bounds, text, font=F_NODE, width_factor=0.9, color=INK):
    x1, y1, x2, y2 = bounds
    lines = wrap(draw, text, font, (x2 - x1) * width_factor)
    spacing = 11
    heights = [draw.textbbox((0, 0), s or ' ', font=font)[3] for s in lines]
    height = sum(heights) + spacing * (len(lines) - 1)
    y = y1 + (y2 - y1 - height) / 2 - 4
    for line, h in zip(lines, heights):
        box = draw.textbbox((0, 0), line, font=font)
        draw.text(((x1 + x2 - (box[2] - box[0])) / 2, y), line, font=font, fill=color)
        y += h + spacing


def box(draw, bounds, text, font=F_NODE, fill=WHITE):
    draw.rectangle(bounds, fill=fill, outline=INK, width=5)
    centered(draw, bounds, text, font)


def diamond(draw, bounds, text, font=F_NODE_BOLD):
    x1, y1, x2, y2 = bounds
    pts = [((x1+x2)//2, y1), (x2, (y1+y2)//2), ((x1+x2)//2, y2), (x1, (y1+y2)//2)]
    draw.polygon(pts, fill=WHITE)
    draw.line(pts + [pts[0]], fill=INK, width=5, joint='curve')
    centered(draw, bounds, text, font, width_factor=0.60)


def terminal(draw, bounds, text):
    draw.ellipse(bounds, fill=WHITE, outline=INK, width=5)
    centered(draw, bounds, text, F_NODE_BOLD)


def arrow(draw, points, color=INK, width=5, head=24):
    draw.line(points, fill=color, width=width, joint='curve')
    (x0, y0), (x1, y1) = points[-2:]
    angle = atan2(y1-y0, x1-x0)
    a = (x1 - head*cos(angle-pi/6), y1 - head*sin(angle-pi/6))
    b = (x1 - head*cos(angle+pi/6), y1 - head*sin(angle+pi/6))
    draw.polygon([(x1, y1), a, b], fill=color)


def label(draw, xy, text):
    draw.text(xy, text, font=F_LABEL, fill=INK, stroke_width=5, stroke_fill=WHITE)


def header(draw, subtitle, number):
    draw.text((140, 86), 'SmartDose ESP32 Flowchart', font=F_TITLE, fill=INK)
    draw.text((142, 180), subtitle, font=F_SUB, fill=MUTED)
    draw.line((140, 242, W-140, 242), fill=INK, width=4)
    draw.line((140, H-175, W-140, H-175), fill='#c9d3d9', width=3)
    draw.text((142, H-145), 'Firmware: SmartDose_Pi_Gateway v3.4.35  |  Pre-Sleep Mode', font=F_FOOT, fill=MUTED)
    draw.text((W-285, H-145), f'{number} / 2', font=F_FOOT, fill=MUTED)


def page1():
    im = Image.new('RGB', (W, H), WHITE); d = ImageDraw.Draw(im)
    header(d, 'Startup, local requests, and background connection', 1)
    terminal(d, (960, 280, 1520, 385), 'START')
    box(d, (730, 450, 1750, 590), 'Initialize ESP32, RTC, LCD, sensors, buttons and motors')
    box(d, (730, 655, 1750, 795), 'Restore saved inventory, safety hold, schedule records and event queue')
    box(d, (730, 860, 1750, 1000), 'Close gate, attempt Hall-sensor homing, then start background workers')
    box(d, (730, 1065, 1750, 1205), '(B) Main loop: check buttons, app commands and RTC schedules', F_NODE)
    for y1,y2 in [(385,450),(590,655),(795,860),(1000,1065)]: arrow(d, [(1240,y1),(1240,y2)])

    diamond(d, (875, 1290, 1605, 1480), 'SOS button pressed?')
    box(d, (155, 1280, 705, 1490), 'Sound alarm; queue SOS alert and optional SMS. Return to main loop (B).', F_SMALL)
    arrow(d, [(1240,1205),(1240,1290)])
    arrow(d, [(875,1385),(705,1385)]); label(d, (750,1335), 'YES')

    diamond(d, (875, 1630, 1605, 1820), 'Refill requested?')
    box(d, (155, 1615, 705, 1835), 'Home and move to selected slot; record confirmed refill and return home. Return to (B).', F_SMALL)
    arrow(d, [(1240,1480),(1240,1630)]); label(d, (1270,1520), 'NO')
    arrow(d, [(875,1725),(705,1725)]); label(d, (750,1675), 'YES')

    diamond(d, (875, 1970, 1605, 2160), 'Dispense request or schedule due?')
    box(d, (155, 1970, 705, 2160), 'No request: continue the main loop (B).', F_SMALL)
    arrow(d, [(1240,1820),(1240,1970)]); label(d, (1270,1865), 'NO')
    arrow(d, [(875,2065),(705,2065)]); label(d, (750,2015), 'NO')

    diamond(d, (875, 2310, 1605, 2500), 'Scheduled dose?')
    box(d, (155, 2310, 705, 2500), 'Manual or app dispense, including emergency: continue to (A).', F_SMALL)
    arrow(d, [(1240,2160),(1240,2310)]); label(d, (1270,2205), 'YES')
    arrow(d, [(875,2405),(705,2405)]); label(d, (750,2355), 'NO')
    box(d, (730, 2590, 1750, 2800), 'For schedules: check safety pause, logs and dose records. Online and offline schedules have separate eligibility checks.', F_NODE)
    arrow(d, [(1240,2500),(1240,2590)]); label(d, (1270,2520), 'YES')
    diamond(d, (875, 2850, 1605, 3040), 'Schedule eligible?')
    box(d, (155, 2850, 705, 3040), 'Do not dispense. Return to the main loop (B).', F_SMALL)
    arrow(d, [(1240,2800),(1240,2850)])
    arrow(d, [(875,2945),(705,2945)]); label(d, (750,2895), 'NO')
    terminal(d, (1010, 3110, 1470, 3215), 'A  →  PAGE 2')
    arrow(d, [(1240,3040),(1240,3110)]); label(d, (1270,3050), 'YES')

    # The cloud worker is concurrent with the local main loop, not a prerequisite.
    d.rounded_rectangle((1810, 1065, 2330, 2540), radius=25, fill=PANEL, outline='#8396a2', width=4)
    centered(d, (1850, 1090, 2290, 1210), 'BACKGROUND WORKERS\n(separate from main loop)', F_SMALL, 0.98)
    box(d, (1850, 1260, 2290, 1415), 'Connect Wi-Fi; sync time and sign in', F_SMALL, BLUE)
    diamond(d, (1875, 1490, 2265, 1670), 'Cloud reachable?', F_NODE_BOLD)
    box(d, (1850, 1750, 2290, 1920), 'Sync configuration and schedules; upload queued events.', F_SMALL)
    box(d, (1850, 1990, 2290, 2160), 'Retry connection. Local controls remain separate.', F_SMALL)
    box(d, (1850, 2230, 2290, 2420), 'SIM800L sends optional SMS alerts; it is not a Firebase internet fallback.', F_SMALL, BLUE)
    arrow(d, [(1750,930),(1840,930),(1840,1065)])
    arrow(d, [(2070,1415),(2070,1490)])
    arrow(d, [(1875,1580),(1830,1580),(1830,1835),(1850,1835)])
    arrow(d, [(2265,1580),(2310,1580),(2310,2075),(2290,2075)])
    d.text((1860, 1695), 'YES', font=F_LABEL, fill=INK)
    d.text((2185, 1695), 'NO', font=F_LABEL, fill=INK)
    d.text((153, 3255), 'A / B are flowchart connectors. Background workers run independently of the local loop.', font=F_FOOT, fill=MUTED)
    return im


def page2():
    im = Image.new('RGB', (W, H), WHITE); d = ImageDraw.Draw(im)
    header(d, 'Dispense attempt, pill-drop check, and result', 2)
    terminal(d, (1010, 280, 1470, 385), 'A  FROM PAGE 1')
    box(d, (730, 445, 1750, 600), 'Check slot, quantity, recorded stock and available local log capacity')
    arrow(d, [(1240,385),(1240,445)])
    diamond(d, (875, 675, 1605, 865), 'Checks passed?')
    box(d, (1790, 665, 2310, 875), 'Reject request and show the reason; return to main loop (B).', F_SMALL)
    arrow(d, [(1240,600),(1240,675)])
    arrow(d, [(1605,770),(1790,770)]); label(d, (1650,720), 'NO')

    box(d, (730, 935, 1750, 1080), 'Attempt to save the automatic-dispensing safety hold')
    arrow(d, [(1240,865),(1240,935)]); label(d, (1270,880), 'YES')
    diamond(d, (875, 1150, 1605, 1340), 'Scheduled dose AND hold save failed?')
    box(d, (1790, 1140, 2310, 1350), 'Do not start the scheduled dose. Show a storage warning; return to (B).', F_SMALL)
    arrow(d, [(1240,1080),(1240,1150)])
    arrow(d, [(1605,1245),(1790,1245)]); label(d, (1650,1195), 'YES')

    box(d, (730, 1410, 1750, 1550), 'Home the carousel using the Hall sensor')
    arrow(d, [(1240,1340),(1240,1410)]); label(d, (1270,1350), 'NO')
    diamond(d, (875, 1620, 1605, 1810), 'Homing successful?')
    box(d, (1790, 1610, 2310, 1820), 'Stop and show Hall fault. A scheduled failure may be logged. Return to (B).', F_SMALL)
    arrow(d, [(1240,1550),(1240,1620)])
    arrow(d, [(1605,1715),(1790,1715)]); label(d, (1650,1665), 'NO')

    box(d, (730, 1880, 1750, 2020), 'Move to the calibrated compartment; close the gate and check the LDR')
    arrow(d, [(1240,1810),(1240,1880)]); label(d, (1270,1825), 'YES')
    diamond(d, (875, 2090, 1605, 2280), 'LDR clear before stroke?')
    box(d, (1790, 2080, 2310, 2290), 'Stop remaining attempts and flag sensor / tray inspection.', F_SMALL)
    arrow(d, [(1240,2020),(1240,2090)])
    arrow(d, [(1605,2185),(1790,2185)]); label(d, (1650,2135), 'NO')

    box(d, (730, 2350, 1750, 2540), 'Servo stroke and wiggles: up to 7, or 10 for C2 / C10. Watch LDR during motion and for 3 seconds after; retry once if needed.', F_SMALL)
    arrow(d, [(1240,2280),(1240,2350)]); label(d, (1270,2290), 'YES')
    diamond(d, (875, 2610, 1605, 2800), 'Drop detected?')
    box(d, (1790, 2600, 2310, 2810), 'After two attempts without confirmation, stop remaining quantity; inspect.', F_SMALL)
    arrow(d, [(1240,2540),(1240,2610)])
    arrow(d, [(1605,2705),(1790,2705)]); label(d, (1650,2655), 'NO')
    box(d, (155, 2600, 705, 2810), 'Reduce stock, open / close gate and chime. Repeat for remaining quantity.', F_SMALL)
    arrow(d, [(875,2705),(705,2705)]); label(d, (750,2655), 'YES')

    box(d, (620, 2940, 1860, 3170), 'Queue result and return home. On failure retain any saved hold; on success preserve any prior hold. Return to (B).', F_NODE)
    arrow(d, [(430,2810),(430,3055),(620,3055)])
    arrow(d, [(2050,2810),(2050,3055),(1860,3055)])
    # The pre-blocked LDR also reaches the same result-and-homing stage.
    arrow(d, [(2310,2185),(2360,2185),(2360,3100),(1860,3100)])
    d.text((153, 3220), 'LDR confirms a chute interruption, not tray pickup or medication ingestion.', font=F_FOOT, fill=MUTED)
    return im


def main():
    pages = [page1(), page2()]
    for i, im in enumerate(pages, 1):
        im.save(OUT / f'ESP32-flowchart-page-{i}.png', dpi=(300, 300), optimize=True)
    pages[0].save(OUT / 'SmartDose-ESP32-flowchart.pdf', 'PDF', resolution=300.0,
                  save_all=True, append_images=pages[1:])
    print('Created two PNG pages and a two-page PDF in', OUT)


if __name__ == '__main__':
    main()
