"""Build a simple native shield icon without external image tooling."""
from pathlib import Path
import math
import struct


def line_distance(x, y, ax, ay, bx, by):
    t = max(0, min(1, ((x-ax)*(bx-ax)+(y-ay)*(by-ay))/((bx-ax)**2+(by-ay)**2)))
    return math.hypot(x-(ax+t*(bx-ax)), y-(ay+t*(by-ay)))


images = []
for size in (16, 32, 48, 64):
    pixels = bytearray()
    shield = [(16, 6), (25, 10), (24, 21), (21, 26), (16, 29), (11, 26), (8, 21), (7, 10), (16, 6)]
    strokes = list(zip(shield, shield[1:])) + [((12,17),(15,20)), ((15,20),(21,13))]
    for py in reversed(range(size)):
        for px in range(size):
            x, y = (px+.5)*32/size, (py+.5)*32/size
            corner = max(0, 7-min(x,32-x)), max(0,7-min(y,32-y))
            alpha = 255 if math.hypot(*corner) <= 7 else 0
            color = (255,255,255) if any(line_distance(x,y,*a,*b)<.8 for a,b in strokes) else (24,118,87)
            pixels.extend((*reversed(color),alpha))
    mask = b'\0' * (((size+31)//32)*4*size)
    image = struct.pack('<IIIHHIIIIII',40,size,size*2,1,32,0,len(pixels),0,0,0,0)+pixels+mask
    images.append((size,image))
offset = 6+16*len(images)
directory = []
for size,image in images:
    directory.append(struct.pack('<BBBBHHII',size,size,0,0,1,32,len(image),offset))
    offset += len(image)
Path(__file__).with_name('openguard.ico').write_bytes(struct.pack('<HHH',0,1,len(images))+b''.join(directory)+b''.join(image for _,image in images))
