"""Made-up photos and documents the capture uploads (before/after photos, estimate, invoice, insurance)."""
import os
from PIL import Image, ImageDraw, ImageFont
F = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
os.makedirs("media", exist_ok=True)


def car(name, label, col):
    im = Image.new("RGB", (800, 600), col); d = ImageDraw.Draw(im)
    d.rounded_rectangle((120, 300, 680, 430), 40, fill=(200, 200, 205))
    d.polygon([(230, 300), (310, 210), (520, 210), (600, 300)], fill=(200, 200, 205))
    d.ellipse((190, 390, 290, 490), fill=(30, 30, 30)); d.ellipse((510, 390, 610, 490), fill=(30, 30, 30))
    d.text((40, 40), label, font=ImageFont.truetype(F, 44), fill="white")
    im.save(f"media/{name}.jpg", quality=85)


def paper(name, text):
    im = Image.new("RGB", (800, 1000), "white")
    ImageDraw.Draw(im).text((40, 40), text, font=ImageFont.truetype(F, 36), fill="black")
    im.save(f"media/{name}.jpg")


car("before1", "Before: rear bumper", (110, 70, 60)); car("before2", "Before: quarter panel", (90, 80, 70))
car("after1", "Completed: rear bumper", (50, 90, 70)); car("after2", "Completed: quarter panel", (50, 80, 90))
paper("coi", "CERTIFICATE OF INSURANCE"); paper("estimate", "ESTIMATE  stock 254901\nRear bumper repair + paint\nTOTAL $780.00")
paper("invoice", "INVOICE  stock 254903\nTOTAL $720.00")
car("walkaround", "", (64, 92, 120))  # the buyer page's stand-in video poster (no words on it)
# a 2-minute 720p walkaround (test pattern) at a normal phone bitrate, for the upload on the final inspection
os.system("ffmpeg -loglevel error -y -f lavfi -i testsrc=size=1280x720:rate=30 -t 120 -c:v libx264 -preset ultrafast "
          "-b:v 1500k -pix_fmt yuv420p media/walkaround.mp4")
