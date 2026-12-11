import io

from PIL import Image

from openride.tiles import DemSampler


def terrarium_png(height_of) -> bytes:
    img = Image.new("RGB", (256, 256))
    px = img.load()
    for y in range(256):
        for x in range(256):
            v = height_of(x, y) + 32768
            r, g = int(v // 256), int(v % 256)
            px[x, y] = (r, g, int((v - int(v)) * 256))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class FakeCache:
    """z14 tile (0,0) is published empty; its parent at z13 slopes west to east."""

    def __init__(self):
        self.empty = terrarium_png(lambda x, y: -32768)
        self.parent = terrarium_png(lambda x, y: 100 + x)

    def get(self, kind, z, x, y):
        if (z, x, y) == (14, 0, 0):
            return self.empty
        if (z, x, y) == (13, 0, 0):
            return self.parent
        return None


def test_empty_tiles_fall_back_to_the_coarser_zoom():
    dem = DemSampler(FakeCache(), zoom=14)
    tile = dem._tile(0, 0)
    assert min(tile) > 0
    # the z14 tile covers the parent's west half: x 0..128 -> heights 100..228
    assert abs(tile[0] - 100) < 1 and abs(tile[255] - 227.5) < 1
