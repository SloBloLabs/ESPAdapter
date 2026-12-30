"""Build the ESP-12F adapter with KiCad 10 and the global SloBlo footprint library."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--overwrite', action='store_true', required=True,
                    help='Replace project outputs, including manual edits')
parser.add_argument('--schematic-only', action='store_true')
parser.add_argument('--libraries', type=Path,
                    default=Path('/Applications/KiCad/KiCad.app/Contents/SharedSupport'))
args = parser.parse_args()
base = args.libraries.resolve()
cli = shutil.which('kicad-cli')
if not cli:
    parser.error('KiCad 10 kicad-cli must be on PATH')
os.chdir(Path(__file__).resolve().parent)
project = Path.cwd()
root = '97620115-7918-48fb-b8c4-332dbd098f49'
sheet = Path('ESPAdapter.kicad_sch')
board = Path('ESPAdapter.kicad_pcb')
serial = iter(range(100000))


def uid(key=None):
    return str(uuid.uuid5(uuid.UUID(root), key or f'item-{next(serial)}'))


def block(s, i):
    depth = 0
    for m in re.finditer(r'"(?:[^"\\]|\\.)*"|[()]', s[i:]):
        depth += (m[0] == '(') - (m[0] == ')')
        if not depth:
            return s[i:i+m.end()]
    raise ValueError(f'Incomplete KiCad expression at {i}')


def subs(s, key):
    return [block(s, m.start()) for m in re.finditer(r'\('+key+r'(?=\s|\()', s)]


def xy(x, y):
    return f'{round(x, 6)} {round(y, 6)}'


def grid(x, y):
    return xy(x*1.27, y*1.27)


def pos(x, y):
    return xy(120+x, 70+y)


lib = {}
sch = []
pcb = []
parts = {}
symbol_ids = {}
if sheet.exists():
    for item in subs(sheet.read_text(), 'symbol'):
        if '(lib_id ' in item:
            ref = re.search(r'\(property "Reference" "([^"]+)"', item)[1]
            symbol_ids[ref] = re.search(r'\(uuid "?([\w-]+)', item)[1]


basic_parts = {
    ('10k', 'Resistor_SMD:R_0603_1608Metric'):
        ('C25804', 'UNI-ROYAL 0603WAF1002T5E, 10 kOhm 1% 100 mW, 0603'),
    ('100n', 'Capacitor_SMD:C_0603_1608Metric'):
        ('C14663', 'YAGEO CC0603KRX7R9BB104, 100 nF 10% 50 V X7R, 0603'),
    ('10u', 'Capacitor_SMD:C_0805_2012Metric'):
        ('C15850', 'Samsung CL21A106KAYNNNE, 10 uF 10% 25 V X5R, 0805'),
}


def symbol(ref, sym, value, x, y, fp='', angle=0, mirror=''):
    if sym not in lib:
        key, name = sym.split(':')
        src = (base/'symbols'/(key+'.kicad_sym')).read_text()
        orig = 'ESP-12E' if name == 'ESP-12F' else name
        s = block(src, src.index('(symbol "'+orig+'"'))
        if orig != name:
            derived = block(src, src.index('(symbol "'+name+'"'))
            drawings = s[s.index('(symbol "', 10):].replace('ESP-12E_', name+'_')
            s = s[:s.index('(property')] + ''.join(subs(derived, 'property')) + drawings
        lib[sym] = s.replace('(symbol "'+orig+'"', '(symbol "'+sym+'"', 1)
    ident = symbol_ids.get(ref, uid(ref))
    if fp:
        parts[ref] = (fp, value, ident)
    transform = f'(mirror {mirror})' if mirror else ''
    st = f'(symbol(lib_id "{sym}")(at {grid(x,y)} {angle}){transform}(unit 1)(uuid "{ident}")'
    if ref.startswith('H'):
        st += '(in_bom no)(in_pos_files no)'
    dx, dy = (3, 0) if ref[0] in 'RC' else (0, -4)
    if ref == 'U1':
        dx, dy = -11, -21
    if ref.startswith('J'):
        dy = -10 if ref == 'J3' else -16
    if ref.startswith('H'):
        dy = -5
    if ref.startswith('#PWR'):
        dy = 5.08 if value == 'GND' else -5.08
    for i, (key, val) in enumerate(zip(('Reference', 'Value', 'Footprint'), (ref, value, fp))):
        hidden = i == 2 or ref.startswith('#FLG') or (ref.startswith('#PWR') and (not i or value == 'GND'))
        offset = (i-1)*2.54
        at = xy(x*1.27+dx, y*1.27+dy+offset)
        if angle:
            at = xy(x*1.27+dy+offset, y*1.27)
        justify = '(justify left)' if dx else ''
        st += f'(property "{key}" "{val}" (at {at} 0) {"(hide yes)" if hidden else ""}(effects(font(size 1.27 1.27)){justify}))'
    if sym in ('Device:R', 'Device:C'):
        lcsc, spec = basic_parts[value, fp]
        description = f'{spec}; LCSC: {lcsc} (JLCPCB Basic)'
        for key, val in [('Description', description), ('LCSC', lcsc)]:
            st += f'(property "{key}" "{val}" (at {grid(x,y)} 0)(hide yes)(effects(font(size 1.27 1.27))))'
    for pin in subs(lib[sym], 'pin'):
        num = re.search(r'\(number "(\d+)"', pin)[1]
        st += f'(pin "{num}"(uuid "{uid(ref+":"+num)}"))'
    sch.append(st+f'(instances(project "ESPAdapter"(path "/{root}"(reference "{ref}")(unit 1)))))')


def wire(*points):
    for a, b in zip(points, points[1:]):
        assert a != b and (a[0] == b[0] or a[1] == b[1]), (a, b)
        sch.append(f'(wire(pts(xy {grid(*a)})(xy {grid(*b)}))(stroke(width 0)(type default))(uuid "{uid()}"))')


def label(net, x, y, left=False):
    sch.append(f'(label "{net}"(at {grid(x,y)} {180 if left else 0})(effects(font(size 1.27 1.27))(justify {"right" if left else "left"} bottom))(uuid "{uid()}"))')


def text(t, x, y, size=1.4):
    sch.append(f'(text "{t}" (exclude_from_sim no)(at {xy(x,y)} 0)(effects(font(size {size} {size}))(justify left bottom))(uuid "{uid()}"))')


# Sheet coordinates are on the 50 mil grid; annotation positions are in mm.
symbol('U1', 'RF_Module:ESP-12F', 'ESP-12F', 117, 88, 'RF_Module:ESP-12E')
for ref, value, x, y, count in [('J1','LEFT',56,86,11), ('J2','RIGHT',169,88,11),
                                ('J3','FTDI Friend',169,60,6)]:
    symbol(ref, f'Connector_Generic:Conn_01x{count:02}', value, x, y,
           f'Connector_PinHeader_2.54mm:PinHeader_1x{count:02}_P2.54mm_Vertical',
           mirror='y' if ref == 'J1' else '')
for i, (x, y) in enumerate([(79,62),(89,62),(141,62),(149,62),(149,102)], 1):
    symbol(f'R{i}', 'Device:R', '10k', x, y, 'Resistor_SMD:R_0603_1608Metric',
           mirror='x' if i in (3,4) else '')
for i, (x, y) in enumerate([(99,59),(110,59),(89,102),(79,102)], 1):
    metric = '0805_2012' if i == 2 else '0603_1608'
    symbol(f'C{i}', 'Device:C', '10u' if i == 2 else '100n', x, y, f'Capacitor_SMD:C_{metric}Metric')
button = 'Button_Switch_SMD:SW_SPST_B3U-1000P'
symbol('SW1', 'Switch:SW_Push', 'RESET', 72, 104, button, angle=90)
symbol('SW2', 'Switch:SW_Push', 'FLASH', 133, 66, button, mirror='y')
for i, (x, y) in enumerate([(79,52),(75,112),(107,65),(129,68),(161,55),(161,91),(157,60),(71,90)], 1):
    net = '+3V3' if i in (1,7,8) else 'GND'
    symbol(f'#PWR{i:02}', 'power:'+net, net, x, y)
symbol('#FLG0001', 'power:PWR_FLAG', 'PWR_FLAG', 82, 52)
symbol('#FLG0002', 'power:PWR_FLAG', 'PWR_FLAG', 77, 112)
for y in (58,66):
    sch.append(f'(no_connect(at {grid(165,y)})(uuid "{uid()}"))')

wire((79,59),(79,52),(82,52),(89,52),(99,52),(110,52),(117,52),(141,52),(149,52),(149,59))
for x, y in [(89,59),(99,56),(110,56),(117,72),(141,59)]:
    wire((x,52),(x,y))
wire((99,62),(99,65),(107,65),(110,65),(110,62))
wire((72,108),(72,112),(75,112),(77,112),(79,112),(89,112),(117,112),(149,112),(149,105))
for x, y in [(79,105),(89,105),(117,102)]:
    wire((x,y),(x,112))
wire((60,76),(79,76),(105,76))
wire((79,65),(79,76),(79,98),(79,99))
wire((72,100),(72,98),(79,98))
wire((60,78),(77,78),(77,84),(105,84))
wire((60,80),(89,80),(105,80))
wire((89,65),(89,80),(89,99))
wire((60,90),(71,90))
for i, net in enumerate(['IO16','IO14','IO12','IO13']):
    wire((60,82+2*i),(65,82+2*i))
    label(net,65,82+2*i)
for i, net in enumerate(['CS0','MISO','IO9']):
    x, y = 73+2*i, 88+2*i
    wire((60,y+4),(x,y+4),(x,y),(105,y))
    label(net,95,y)
for net, y in [('RST',76),('EN',80),('ADC',84)]:
    label(net,95,y)
for i, net in enumerate(['IO10','MOSI','CLK']):
    y = 94+2*i
    x = 98 if i == 2 else 99
    wire((105,y),(x,y))
    label(net,x,y,True)
wire((129,66),(129,68))
wire((137,66),(141,66))
wire((141,65),(141,66),(141,76),(129,76))
wire((129,80),(149,80),(149,65))
wire((129,78),(165,78))
wire((129,82),(151,82),(151,80),(165,80))
wire((129,84),(165,84))
wire((129,86),(153,86),(153,82),(165,82))
wire((129,94),(149,94),(149,90),(165,90))
wire((149,99),(149,94))
for i, net in enumerate(['IO0','TX','IO2','RX','IO4','IO5','IO12','IO13','IO14','IO15','IO16']):
    y = 76+2*i
    if i in (6,7,8,10):
        wire((129,y),(137,y))
    label(net,137,y)
for y, net in [(86,'IO0'),(88,'IO2'),(94,'CLK'),(96,'MOSI'),(98,'IO10')]:
    wire((165,y),(160,y))
    label(net,160,y,True)
wire((165,92),(163,92),(163,91),(161,91))
wire((165,56),(163,56),(163,55),(161,55))
wire((165,60),(157,60))
for y, net in [(62,'RX'),(64,'TX')]:
    wire((165,y),(162,y))
    label(net,162,y,True)
for p in [(79,52),(82,52),(89,52),(99,52),(110,52),(117,52),(141,52),(107,65),
          (79,76),(89,80),(79,98),(141,66),(149,94),(75,112),(77,112),(79,112),(89,112),(117,112),
          (187,107),(191,107),(195,107)]:
    sch.append(f'(junction(at {grid(*p)})(diameter 0)(color 0 0 0 0)(uuid "{uid()}"))')
for i, x in enumerate([187,191,195,199], 1):
    symbol(f'H{i}', 'Mechanical:MountingHole_Pad', 'M2.5', x, 103,
           'MountingHole:MountingHole_2.7mm_M2.5_Pad')
    wire((x,105),(x,107))
wire((187,107),(199,107))
wire((187,108),(187,107))
symbol('#PWR09', 'power:GND', 'GND', 187, 108)
text('ESP-12F   /   Breadboard adapter     1.0',24,20,2.5)
text('VCC = 3.3 V regulated, >= 500 mA. No 5 V!',223.774,74.518)
text('J3: GND / NC / VCC / TXD / RXD / NC (FTDI side)',223.774,80.518)
text('Hold FLASH, pulse RESET, release FLASH to program.',25.146,61.454)
text('Press RESET alone to run from flash.',25.146,67.454)
text('CS0, MISO, IO9, IO10, MOSI, CLK: reserved for flash.',25.146,76.454)
text('ADC: 0 to 1 V. All digital I/O: 3.3 V.',25.146,82.454)


def silk(t, x, y, h=.8, a=0, back=False):
    layer = 'B' if back else 'F'
    justify = '(justify mirror)' if back else ''
    pcb.append(f'(gr_text "{t}" (at {pos(x,y)} {a})(layer "{layer}.SilkS")(effects(font(size {max(h,.8)} {h})(thickness 0.12)){justify}))')


def global_footprint_library(name):
    if sys.platform == 'darwin':
        config = Path.home()/'Library/Preferences/kicad'
    elif sys.platform == 'win32':
        config = Path(os.environ['APPDATA'])/'kicad'
    else:
        config = Path(os.environ.get('XDG_CONFIG_HOME', Path.home()/'.config'))/'kicad'
    config = Path(os.environ.get('KICAD_CONFIG_HOME', config))/'10.0'
    table = config/'fp-lib-table'
    for entry in subs(table.read_text(), 'lib'):
        if not re.search(r'\(name\s+"?'+re.escape(name)+r'"?\)', entry):
            continue
        if '(disabled)' in entry:
            raise ValueError(f'{name} is disabled in {table}')
        uri = re.search(r'\(uri\s+(?:"([^"]+)"|([^)\s]+))\)', entry)
        if not uri:
            raise ValueError(f'Missing URI for {name} in {table}')
        common = config/'kicad_common.json'
        settings = json.loads(common.read_text()) if common.exists() else {}
        paths = {'KICAD10_FOOTPRINT_DIR': str(base/'footprints'),
                 **settings.get('environment', {}).get('vars', {}), **os.environ}
        return Path(re.sub(r'\$\{([^}]+)\}', lambda m: paths[m[1]], uri[1] or uri[2])).expanduser()
    raise ValueError(f'Add {name} to the global KiCad footprint table: {table}')


def logo():
    artwork = (global_footprint_library('SloBlo')/'SloBlo_Logo.kicad_mod').read_text()
    # Preserve the exposed copper lettering (F.Mask) and the four silkscreen accents.
    polygons = subs(artwork, 'fp_poly')
    if not polygons:
        raise ValueError('SloBlo:SloBlo_Logo contains no artwork polygons')
    # KiCad classifies legacy (module ...) footprints as through-hole by default.
    mounting = 'through_hole ' if artwork.lstrip().startswith('(module ') else ''
    for attr in subs(artwork, 'attr'):
        for kind in ('through_hole', 'smd'):
            if kind in attr:
                mounting = kind + ' '
    pcb.append(f'(footprint "SloBlo:SloBlo_Logo"(layer "F.Cu")(uuid "{uid("LOGO1")}")'
               f'(at {pos(.015,19.408)})'
               '(property "Reference" "LOGO1" (at 0 0 0)(layer "F.SilkS")(hide yes))'
               '(property "Value" "SloBlo" (at 0 0 0)(layer "F.SilkS")(hide yes))'
               f'(attr {mounting}board_only exclude_from_pos_files exclude_from_bom)'
               + ''.join(polygons) + ')')


def place(ref, x, y, rot=0, back=False):
    fp, value, ident = parts[ref]
    folder, f = fp.split(':')
    m = (base/'footprints'/(folder+'.pretty')/(f+'.kicad_mod')).read_text()
    m = f'(footprint "{fp}"(layer "F.Cu")(uuid "{uid()}")(at {pos(x,y)} {rot})(path "/{ident}")'+m[m.index('(descr '):]
    m = re.sub(r'\(uuid "[^"]*"\)', lambda _: f'(uuid "{uid()}")', m)
    for zone in subs(m, 'zone'):
        def translate(match):
            return '(xy '+pos(x+float(match[1]),y+float(match[2]))+')'
        m = m.replace(zone, re.sub(r'\(xy (\S+) ([^ )]+)\)', translate, zone))
    for prop in subs(m, 'property')[:2]:
        k, v = ('Reference',ref) if '"Reference"' in prop else ('Value',value)
        m = m.replace(prop,re.sub(r'^\(property "[^"]*" "[^"]*"',f'(property "{k}" "{v}" (hide yes)',prop))
    for pad in subs(m, 'pad'):
        net = pins[ref, pad.split('"')[1]]
        pad2 = re.sub(r'\(at (\S+) ([^ )]+)\)',rf'(at \1 \2 {rot})',pad) if rot else pad
        m = m.replace(pad, pad2[:-1]+f'(net "{net}"))')
    if back:
        # All rear passives have symmetric pads on the local X axis.
        m = m.replace('"F.', '"B.')
        m = re.sub(r'\(at 0 (\S+) 0\)', lambda a: f'(at 0 {-float(a[1])} 180)',m)
        for item in subs(m,'effects'):
            m = m.replace(item, item[:-1]+'(justify mirror))', 1)
        m = re.sub(r'\((start|end) (\S+) ([^)]+)\)',
                   lambda a: f'({a[1]} {a[2]} {-float(a[3])})', m)
    pcb.append(m)


def route(net, *pts, b=False, w=.25):
    layer = 'B.Cu' if b else 'F.Cu'
    for p, q in zip(pts, pts[1:]):
        pcb.append(f'(segment(start {pos(*p)})(end {pos(*q)})(width {w})(layer "{layer}")(net "{net}"))')


def via(net, x, y):
    pcb.append(f'(via(at {pos(x,y)})(size 0.65)(drill 0.3)(layers "F.Cu" "B.Cu")(net "{net}"))')


# Mirror the mounting tabs about the middle pin of the 11-pin headers.
header_y = -5.39
center_y = header_y + 5*2.54
button_y = 17.376
ftdi_y = 26.3


def mirror_y(y):
    return round(2*center_y-y, 5)


def outline():
    # Clockwise, starting at the left mounting tab. Inner corners allow a 1 mm mill.
    start = (-12,-14.6)
    points = [
        (-9.6,-14.6), (-8.6,-13.6,-8.89289,-14.30711),
        (-8.6,-5.8), (-8.1,-5.3,-8.45355,-5.44645),
        (8.1,-5.3), (8.6,-5.8,8.45355,-5.44645),
        (8.6,-13.6), (9.6,-14.6,8.89289,-14.30711),
        (12,-14.6), (15.6,-11,14.54558,-13.54558),
        (15.6,-9.6), (13.3,-7.3), (13.3,mirror_y(-7.3)), (15.6,mirror_y(-9.6)),
        (15.6,mirror_y(-11)), (12,mirror_y(-14.6),14.54558,mirror_y(-13.54558)),
        (-12,mirror_y(-14.6)), (-15.6,mirror_y(-11),-14.54558,mirror_y(-13.54558)),
        (-15.6,mirror_y(-9.6)), (-13.3,mirror_y(-7.3)), (-13.3,-7.3), (-15.6,-9.6),
        (-15.6,-11), (-12,-14.6,-14.54558,-13.54558)]
    for x,y,*mid in points:
        kind = 'arc' if mid else 'line'
        through = f'(mid {pos(*mid)})' if mid else ''
        pcb.append(f'(gr_{kind}(start {pos(*start)}){through}(end {pos(x,y)})(stroke(width 0.05)(type default))(layer "Edge.Cuts"))')
        start = x,y


def layout():
    outline()
    place('U1',0,0)
    for i, (x,y) in enumerate([(-12,-11),(12,-11),(-12,mirror_y(-11)),(12,mirror_y(-11))],1):
        place(f'H{i}',x,y)
    for side, ref in [(-1,'J1'),(1,'J2')]:
        place(ref,side*11.43,header_y)
        for j in range(11):
            net = pins[ref,str(j+1)]
            name = net.lstrip('/+')
            y = header_y+j*2.54
            short = name.replace('IO','').replace('MISO','MI').replace('MOSI','MO')
            silk(short,side*9.45,y,.63,90)
            if j == 0:
                silk(name,side*9.45,y,.63,90,True)
            else:
                silk(name,side*8.35,y,.82,0,True)
            if j < 8:
                py = -3.5+j*2
                route(net,(side*7.6,py),(side*(11.43-abs(y-py)),py),(side*11.43,y),
                      w=.55 if j==7 else .25)
    # Fan out the flash bus above the switches, clear of the logo mask openings.
    route('/CS0',(-5,12),(-6.42,12),(-9.35,14.93),(-11.43,14.93))
    route('/MISO',(-3,12),(-3,13.66),(-3.16,13.82),(-6.065,13.82),(-9.715,17.47),(-11.43,17.47))
    route('/IO9',(-1,12),(-1,12.93),(-2.525,14.455),(-6.063604,14.455),(-11.43,19.821396),(-11.43,20.01))
    route('/IO10',(1,12),(1,12.9),(2.555,14.455),(7.635,14.455),(9.54,16.36),(9.54,18.12),(11.43,20.01))
    route('/MOSI',(3,12),(3,13.63),(3.19,13.82),(8.27,13.82),(11.43,16.98),(11.43,17.47))
    route('/CLK',(5,12),(6.3,12),(6.85,12.55),(9.05,12.55),(11.43,14.93),w=.2)
    for ref, x in [('SW1',-5.192),('SW2',5.476)]:
        place(ref,x,button_y)
        pcb.append(f'(gr_text "{parts[ref][1]}" (at {pos(x,button_y+2.54)} 0)'
                   '(layer "F.SilkS" knockout)(effects(font(face "Impact")'
                   '(size 1.016 1.016)(thickness 0.1778)(bold yes))))')
    logo()
    place('J3',-6.35,ftdi_y,90)
    for i,t in enumerate(['GND','NC','3V3','RX','TX','NC']):
        silk(t,-6.35+2.54*i,ftdi_y+2.15,.72)
    silk('FTDI  3V3 ONLY',0,23.5,.95,0,True)
    silk('ESP-12F',0,16,1.3,0,True)
    for ref,x,y in [('R1',-5,-2),('R2',-5,2),('C4',-1.5,-2),('C3',-1.5,2),
                    ('C1',-5,10.5),('C2',-5,13),('R3',5,4.5),('R4',5,6.5),('R5',5,8.5)]:
        place(ref,x,y,back=True)
        if ref in ('R3','R4','R5'):
            silk(ref,2.4,y,.7,0,True)
        else:
            silk(ref,x,y+1.5 if ref in ('C2','C3','C4') else y-1.25,.7,0,True)
    v, g = '+3V3', 'GND'
    via(v,-7.6,11.7)
    route(v,(-7.6,10.5),(-7.6,11.7),w=.7)
    route(v,(-7.6,11.7),(-6.975,11.7),(-5.775,10.5),(-5.775,8),(-5.825,7.95),(-5.825,2),(-5.825,-2),b=True,w=.55)
    route(v,(-5.775,10.5),(-5.775,12.825),(-5.95,13),(-5.95,ftdi_y-6.2),(-1.27,ftdi_y-1.52),(-1.27,ftdi_y),b=True,w=.65)
    via(v,-5.775,8)
    via(v,5.5,2)
    route(v,(-5.775,8),(-2.175,8),(3.825,2),(5.5,2),w=.45)
    route(v,(5.5,2),(5.825,2.325),(5.825,4.5),(5.825,6.5),b=True,w=.45)
    route('/RST',(-11.43,-5.39),(-9.34,-3.3),(-5.475,-3.3),(-4.175,-2),(-2.275,-2),b=True)
    via('/RST',-3.2,-2)
    via('/RST',-3.2,6)
    route('/RST',(-3.2,-2),(-3.2,6))
    route('/RST',(-3.2,6),(-3.2,15.725),b=True)
    via('/RST',-3.2,15.725)
    route('/RST',(-3.492,button_y),(-3.365,button_y),w=.2)
    route('/RST',(-3.492,button_y),(-3.492,16.017),(-3.2,15.725),w=.2)
    via('/EN',-4.175,.6)
    route('/EN',(-7.6,.5),(-4.275,.5),(-4.175,.6))
    route('/EN',(-4.175,.6),(-4.175,2),(-2.275,2),b=True)
    via('/IO2',4.175,5.5)
    route('/IO2',(7.6,6.5),(5.175,6.5),(4.175,5.5))
    route('/IO2',(4.175,5.5),(4.175,6.5),b=True)
    via('/IO0',4.175,3.55)
    route('/IO0',(7.6,4.5),(5.125,4.5),(4.175,3.55))
    route('/IO0',(4.175,3.55),(4.175,4.5),b=True)
    route('/IO0',(3.952,15.344),(3.444,14.836),(3.444,5.231),(4.175,4.5),b=True)
    via('/IO0',3.952,15.344)
    route('/IO0',(3.776,button_y),(3.776,15.52),(3.952,15.344),w=.2)
    route('/IO15',(11.43,9.85),(5.525,9.85),(4.175,8.5),b=True)
    route('/TX',(1.666,23.98),(1.412,23.614),(1.412,-3.812),(1.7,-4.1),(10.14,-4.1),(11.43,header_y),b=True)
    via('/TX',1.666,23.98)
    route('/TX',(1.666,23.98),(3.81,26.124),(3.81,ftdi_y))
    route('/RX',(11.43,-2.85),(3.65,-2.85),(2.428,-1.628),(2.428,25.142),(1.27,ftdi_y),b=True)
    for x,y in [(-4.8,9.45),(7.6,11.75),(-.7,0),(-.7,4),
                (-7.8,22.5),(7.8,22.5),(0,18),(-8,18.7),(8,18.7)]:
        via(g,x,y)
    for layer in ['F','B']:
        pcb.append(f'(zone(net "GND")(layer "{layer}.Cu")(hatch edge 0.5)(connect_pads yes(clearance 0.25))(min_thickness 0.2)(fill yes(thermal_gap 0.3)(thermal_bridge_width 0.4))(polygon(pts(xy 104 55)(xy 136 55)(xy 136 100)(xy 104 100))))')


def check(kind, action, file, *flags):
    report = file.with_suffix('.'+action)
    subprocess.run([cli,kind,action,*flags,'-o',report,file],check=True)
    problems = report.read_text()
    for issue in re.findall(r'^\[.*?(?=^\[|^\*\*|\Z)', problems, re.M | re.S):
        print(issue)
        # The stock ESP-12E outline crosses the antenna cutout on both sides.
        if not (issue.startswith('[silk_edge_clearance]') and '; warning' in issue
                and 'Segment of U1 on F.Silkscreen' in issue):
            raise SystemExit(1)


with tempfile.TemporaryDirectory(dir=project) as tmp:
    work = Path(tmp)
    shutil.copy('ESPAdapter.kicad_pro',work)
    output = work/sheet
    output.write_text(f'(kicad_sch(version 20260306)(generator "eeschema")(uuid "{root}")(paper "A4")(lib_symbols '+''.join(lib.values())+')\n'+'\n'.join(sch)+'(sheet_instances(path "/"(page "1"))))')
    subprocess.run([cli,'sch','upgrade','--force',output],check=True)
    check('sch','erc',output)
    if not args.schematic_only:
        netlist = work/'nets.xml'
        subprocess.run([cli,'sch','export','netlist','--format','kicadxml','-o',netlist,output],check=True)
        pins = {(node.attrib['ref'],node.attrib['pin']): net.attrib['name']
                for net in ET.parse(netlist).findall('nets/net') for node in net.findall('node')}
        layout()
        template = (base/'template/EuroCard160mmX100mm/EuroCard160mmX100mm.kicad_pcb').read_text()
        layers = block(template,template.index('(layers'))
        data = '(kicad_pcb(version 20260206)(generator "pcbnew")(general(thickness 1.6))(paper "A4")'+layers+'(net 0 "")'
        body = '\n'.join(pcb)
        for i,name in enumerate(sorted(set(pins.values())),1):
            data += f'(net {i} "{name}")'
            body = body.replace(f'(zone(net "{name}")',f'(zone(net {i})(net_name "{name}")').replace(f'(net "{name}")',f'(net {i} "{name}")')
        body = re.sub(r'(\((?:segment|via)\(.*?\(net \d+) "[^"]+"',r'\1',body)
        (work/board).write_text(data+body+')')
        check('pcb','drc',work/board,'--refill-zones','--save-board','--schematic-parity','--all-track-errors')
        (work/board).replace(board)
    output.replace(sheet)
