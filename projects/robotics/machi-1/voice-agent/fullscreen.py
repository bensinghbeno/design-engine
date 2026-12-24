"""Enter fullscreen with a native touch; verify the actual Android toolbar."""
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

def adb(*args):
    return subprocess.check_output(['adb', '-d', 'shell', *args], timeout=12)

def snapshot():
    path = '/data/local/tmp/machi-window.xml'
    adb('uiautomator', 'dump', path)
    return {n.get('resource-id'): n for n in ET.fromstring(adb('cat', path)).iter('node')}

prefix = 'com.android.chrome:id/'
for _ in range(4):
    ui = snapshot()
    address = ui.get(prefix + 'url_bar')
    if address is None or address.get('text') not in (sys.argv[1], sys.argv[1].split('://', 1)[1]):
        continue
    holder = ui[prefix + 'compositor_view_holder']
    x, y, right, bottom = map(int, re.findall(r'\d+', holder.get('bounds')))
    toolbar = ui[prefix + 'toolbar']
    top = int(re.findall(r'\d+', toolbar.get('bounds'))[-1])
    adb('input', 'tap', str(x + (right-x)//8), str((top+bottom)//2))
    after = snapshot()
    if prefix+'toolbar' not in after and b'com.android.chrome/' in next((l for l in adb('dumpsys','window').splitlines() if b'mCurrentFocus=' in l), b''):
        print('Fullscreen verified: Android Chrome toolbar hidden.')
        break
else:
    sys.exit('Chrome toolbar could not be verified as hidden.')