from __future__ import annotations
import hashlib, json, urllib.request, os
from datetime import datetime, timezone
from pathlib import Path
from shapely.geometry import box, shape
import rasterio

ROOT=Path(__file__).resolve().parents[1]
ASSET_ROOT=ROOT/'data/external/public-exposure-geoboundaries'
PROFILE_ROOT=ROOT/'data/external/public-exposure-geoboundaries'
STATE=PROFILE_ROOT/'data/processed/uttarakhand_state_geoboundaries_odbl.geojson'
RAW=ROOT/'data/raw/copdem_glo30'
MANIFEST=ASSET_ROOT/'data_sources/copdem_tiles_manifest.json'
BUCKET='https://copernicus-dem-30m.s3.amazonaws.com'
TILE_LIST=f'{BUCKET}/tileList.txt'

def sha256(p:Path)->str:
 h=hashlib.sha256()
 with p.open('rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
 return h.hexdigest()

def md5(p:Path)->str:
 h=hashlib.md5()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
 return h.hexdigest()

def head(url:str)->dict[str,str]:
 req=urllib.request.Request(url,method='HEAD',headers={'User-Agent':'SafeYatra-Uttarakhand-data-client/0.1'})
 with urllib.request.urlopen(req,timeout=45) as r:
  return {'last_modified':r.headers.get('Last-Modified',''),'content_length':r.headers.get('Content-Length',''),'etag':r.headers.get('ETag','').strip('"')}

def download(url:str,dest:Path)->str:
 req=urllib.request.Request(url,headers={'User-Agent':'SafeYatra-Uttarakhand-data-client/0.1'})
 with urllib.request.urlopen(req,timeout=120) as r, dest.open('wb') as f:
  lm=r.headers.get('Last-Modified','')
  while block:=r.read(2*1024*1024): f.write(block)
 return lm

def main()->None:
 state_fc=json.loads(STATE.read_text(encoding='utf-8'))
 geom=shape(state_fc['features'][0]['geometry'])
 req=urllib.request.Request(TILE_LIST,headers={'User-Agent':'SafeYatra-Uttarakhand-data-client/0.1'})
 tile_names=set(urllib.request.urlopen(req,timeout=60).read().decode('utf-8').split())
 tiles=[]
 for lon in range(int(geom.bounds[0]),int(geom.bounds[2])+1):
  for lat in range(int(geom.bounds[1]),int(geom.bounds[3])+1):
   if not geom.intersects(box(lon,lat,lon+1,lat+1)): continue
   n=f'Copernicus_DSM_COG_10_N{lat:02d}_00_E{lon:03d}_00_DEM'
   if n in tile_names: tiles.append(n)
 RAW.mkdir(parents=True,exist_ok=True)
 results=[]
 for i,name in enumerate(tiles,1):
  url=f'{BUCKET}/{name}/{name}.tif'; path=RAW/f'{name}.tif'
  remote=head(url)
  valid=path.exists() and path.stat().st_size==int(remote['content_length'] or -1)
  if valid and len(remote['etag'])==32:
   valid=md5(path)==remote['etag']
  if not valid:
   print(f'Downloading {i}/{len(tiles)} {name}',flush=True)
   temp=path.with_suffix('.tif.part')
   download(url,temp)
   if temp.stat().st_size!=int(remote['content_length'] or -1):
    temp.unlink(missing_ok=True)
    raise RuntimeError(f'Download size mismatch for {name}')
   if len(remote['etag'])==32 and md5(temp)!=remote['etag']:
    temp.unlink(missing_ok=True)
    raise RuntimeError(f'ETag/MD5 mismatch for {name}')
   temp.replace(path)
  else: print(f'Using existing {i}/{len(tiles)} {name}',flush=True)
  with rasterio.open(path) as ds:
   if ds.count<1 or ds.width<100 or ds.height<100: raise RuntimeError(f'Invalid DEM tile {name}')
   result={'tile':name,'path':str(path.relative_to(ROOT)),'sha256':sha256(path),'md5':md5(path),'etag':remote['etag'],'bytes':path.stat().st_size,'last_modified':remote['last_modified'],'crs':str(ds.crs),'bounds':[ds.bounds.left,ds.bounds.bottom,ds.bounds.right,ds.bounds.top],'resolution':[ds.res[0],ds.res[1]],'nodata':ds.nodata,'dtype':ds.dtypes[0],'width':ds.width,'height':ds.height,'intersects_state':box(*ds.bounds).intersects(geom)}
  results.append(result)
  print(f'Validated {name}: {result["bytes"]//1048576} MiB, CRS {result["crs"]}, {result["width"]}x{result["height"]}',flush=True)
 manifest={'generated_utc':datetime.now(timezone.utc).isoformat(),'source':'Copernicus DEM GLO-30 Public, accessed from AWS public bucket','readme':'https://copernicus-dem-30m.s3.amazonaws.com/readme.html','license':'COP-DEM-GLO-30-F general-public license; reproduction, distribution, public communication, adaptation, modification and combination permitted subject to source/modified-data/no-liability notices and the license terms','license_url':'https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf','source_notice':'© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.','modified_data_notice':'produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved','no_liability_notice':'The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM-30','data_type':'DSM (includes vegetation/buildings; not bare-earth terrain)','crs':'tiles are recorded individually below','tile_count':len(results),'tiles':results}
 MANIFEST.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
 print(json.dumps({'tile_count':len(results),'total_bytes':sum(x['bytes'] for x in results),'manifest':str(MANIFEST.relative_to(ROOT))},indent=2))
if __name__=='__main__': main()
