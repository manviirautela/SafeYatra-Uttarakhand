"""Bounded-memory PNG tiles for local provisional raster inspection."""
from __future__ import annotations

from functools import lru_cache
from io import BytesIO
from threading import Lock


# GDAL otherwise sizes its block cache against host memory, not the Render
# instance limit. Its cache settings are shared within the Gunicorn process.
_raster_lock = Lock()
_gdal_cache_bytes = 8 * 1024 * 1024
_warp_memory_mb = 8


@lru_cache(maxsize=192)
def render_ahp_class_tile(path: str, z: int, x: int, y: int) -> bytes:
    """Render one 256 px XYZ class tile; cache is bounded by tile count."""
    import numpy as np
    import rasterio
    from PIL import Image
    from rasterio.enums import Resampling
    from rasterio.transform import from_bounds
    from rasterio.vrt import WarpedVRT

    n = 2**z
    tile_span = 2 * 20037508.342789244 / n
    left = -20037508.342789244 + x * tile_span
    top = 20037508.342789244 - y * tile_span
    bounds = (left, top - tile_span, left + tile_span, top)
    transform = from_bounds(*bounds, 256, 256)
    with _raster_lock, rasterio.Env(GDAL_CACHEMAX=_gdal_cache_bytes), rasterio.open(path) as source:
        with WarpedVRT(
            source,
            crs="EPSG:3857",
            transform=transform,
            width=256,
            height=256,
            dtype="uint8",
            nodata=0,
            warp_mem_limit=_warp_memory_mb,
            resampling=Resampling.nearest,
        ) as vrt:
            classes = vrt.read(1)
    rgba = np.zeros((256, 256, 4), dtype=np.uint8)
    colors = {
        1: (36, 107, 69, 205),
        2: (165, 189, 72, 205),
        3: (243, 220, 102, 205),
        4: (243, 154, 67, 205),
        5: (168, 50, 50, 205),
    }
    for value, color in colors.items():
        rgba[classes == value] = color
    output = BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(output, format="PNG", optimize=True)
    return output.getvalue()


@lru_cache(maxsize=64)
def render_ahp_coverage_tile(path: str, z: int, x: int, y: int, state_wkb: bytes) -> bytes:
    """Render mapped AHP cells versus internal NoData, transparent outside state."""
    import numpy as np
    import rasterio
    from PIL import Image
    from pyproj import Transformer
    from rasterio.enums import Resampling
    from rasterio.features import rasterize
    from rasterio.transform import from_bounds
    from rasterio.vrt import WarpedVRT
    from shapely import wkb
    from shapely.ops import transform as transform_geometry

    n=2**z;span=2*20037508.342789244/n
    left=-20037508.342789244+x*span;top=20037508.342789244-y*span
    bounds=(left,top-span,left+span,top); affine=from_bounds(*bounds,256,256)
    with _raster_lock, rasterio.Env(GDAL_CACHEMAX=_gdal_cache_bytes), rasterio.open(path) as source:
        with WarpedVRT(source,crs="EPSG:3857",transform=affine,width=256,height=256,dtype="uint8",nodata=0,warp_mem_limit=_warp_memory_mb,resampling=Resampling.nearest) as vrt:
            values=vrt.read(1)
    state=wkb.loads(state_wkb)
    projected=transform_geometry(Transformer.from_crs("EPSG:4326","EPSG:3857",always_xy=True).transform,state)
    inside=rasterize([(projected,1)],out_shape=(256,256),transform=affine,fill=0,dtype="uint8").astype(bool)
    rgba=np.zeros((256,256,4),dtype=np.uint8)
    rgba[inside & (values>0)]=(49,128,82,150)
    rgba[inside & (values==0)]=(156,101,47,170)
    output=BytesIO();Image.fromarray(rgba,mode="RGBA").save(output,format="PNG",optimize=True)
    return output.getvalue()
