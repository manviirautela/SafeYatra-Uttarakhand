from __future__ import annotations
import hashlib,json,urllib.request,urllib.error,urllib.parse,re
import concurrent.futures,shutil,time
import os
import sys
from datetime import datetime,timezone
from pathlib import Path
import osmium
from shapely.geometry import LineString,Point,shape

ROOT=Path(__file__).resolve().parents[1]
ASSET_ROOT=Path(os.environ.get('SAFETYATRA_ASSET_ROOT',ROOT)).resolve()
PBF=ROOT/'data/raw/osm/central-zone-latest.osm.pbf'
INDEX=ROOT/'data/interim/osm-central-node-location-cache'
STATE=ASSET_ROOT/'data/processed/uttarakhand_state.geojson'
REGION=ROOT/'data/raw/osm/central-zone.geojson'
OUT=ASSET_ROOT/'data/processed/uttarakhand_osm_road_ways.geojson'
WATER_OUT=ASSET_ROOT/'data/processed/uttarakhand_osm_waterways.geojson'
PLACES_OUT=ASSET_ROOT/'data/processed/uttarakhand_osm_places.geojson'
MANIFEST=ASSET_ROOT/'data_sources/osm_roads_manifest.json'
URL='https://download.geofabrik.de/asia/india/central-zone/central-zone-latest.osm.pbf'
REGION_URL='https://download.geofabrik.de/asia/india/central-zone.geojson'
PLACE_TYPES={'city','town','village','hamlet','isolated_dwelling','locality','neighbourhood','suburb','quarter','farm'}

def make_place_feature(node_id:int,tags:dict[str,str],lon:float,lat:float,state_geom):
 place_type=tags.get('place')
 name=tags.get('name:en') or tags.get('name')
 if not name or place_type not in PLACE_TYPES:return None
 if not state_geom.covers(Point(lon,lat)):return None
 props={'osm_node_id':int(node_id),'name':name,'place':place_type}
 for key in ('name:en','name:hi','alt_name','official_name','population','wikidata'):
  if key in tags:props[key]=tags[key]
 return {'type':'Feature','id':f'node/{node_id}','properties':props,'geometry':{'type':'Point','coordinates':[lon,lat]}}

def sha256(path:Path)->str:
 h=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

def secure_geofabrik_url(location:str)->str:
 parsed=urllib.parse.urlsplit(location)
 if parsed.hostname!='download.geofabrik.de' or parsed.scheme not in {'http','https'}:
  raise RuntimeError('Geofabrik redirect host is not allowlisted.')
 if not re.fullmatch(r'/asia/india/central-zone/central-zone-\d{6}\.osm\.pbf',parsed.path):
  raise RuntimeError('Geofabrik redirect did not identify a dated Central Zone extract.')
 return urllib.parse.urlunsplit(('https',parsed.netloc,parsed.path,'',''))

class _NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,req,fp,code,msg,headers,newurl):
  return None

def resolve_download()->tuple[str,dict]:
 req=urllib.request.Request(URL,method='HEAD',headers={'User-Agent':'SafeYatra-Uttarakhand/0.1'})
 opener=urllib.request.build_opener(_NoRedirect())
 try:
  response=opener.open(req,timeout=60)
 except urllib.error.HTTPError as response:
  if response.code not in {301,302,307,308}:
   raise
  download_url=secure_geofabrik_url(response.headers.get('Location',''))
  response.close()
 else:
  download_url=response.geturl()
  response.close()
 req=urllib.request.Request(download_url,method='HEAD',headers={'User-Agent':'SafeYatra-Uttarakhand/0.1'})
 with urllib.request.urlopen(req,timeout=60) as response:
  if response.status!=200:
   raise RuntimeError(f'Geofabrik HTTPS extract returned HTTP {response.status}.')
  expected=int(response.headers.get('Content-Length','0'))
  if expected<=0:
   raise RuntimeError('Geofabrik extract response omitted its content length.')
  metadata={'last_modified':response.headers.get('Last-Modified',''),
            'etag':response.headers.get('ETag','').strip('"'),'bytes':expected,
            'source_url':download_url,'latest_alias':URL}
 return download_url,metadata

def download()->dict:
 PBF.parent.mkdir(parents=True,exist_ok=True)
 source_url,meta=resolve_download(); expected=meta['bytes']
 if PBF.exists() and PBF.stat().st_size!=expected:
  raise RuntimeError('Existing PBF size differs from current Geofabrik extract; refusing to overwrite an existing source input.')
 if not PBF.exists():
  temp=PBF.with_suffix('.pbf.part')
  parts=ROOT/'data/interim/osm-central-download-parts'; parts.mkdir(parents=True,exist_ok=True)
  chunk_size=8*1024*1024
  ranges=[(start,min(start+chunk_size-1,expected-1)) for start in range(0,expected,chunk_size)]
  print(f'Downloading Geofabrik Central Zone PBF in {len(ranges)} verified byte ranges ({expected:,} bytes; 4 concurrent requests)',flush=True)
  def fetch_range(item):
   index,(start,end)=item; part=parts/f'{index:04d}.part'; wanted=end-start+1
   if part.exists() and part.stat().st_size==wanted: return index
   for attempt in range(4):
    headers={'User-Agent':'SafeYatra-Uttarakhand/0.1 (OSM data ingest)','Range':f'bytes={start}-{end}'}
    if meta['etag']: headers['If-Match']=f'"{meta["etag"]}"'
    req=urllib.request.Request(source_url,headers=headers)
    try:
     with urllib.request.urlopen(req,timeout=180) as response:
      content_range=response.headers.get('Content-Range','')
      if response.status!=206 or content_range!=f'bytes {start}-{end}/{expected}': raise RuntimeError(f'Unexpected range response: {response.status} {content_range}')
      temp_part=part.with_suffix('.part.tmp')
      with temp_part.open('wb') as out: shutil.copyfileobj(response,out,length=1024*1024)
     if temp_part.stat().st_size!=wanted: temp_part.unlink(missing_ok=True); raise RuntimeError(f'Range size mismatch at {start}')
     temp_part.replace(part); return index
    except Exception:
     if attempt==3: raise
     time.sleep(2**attempt)
  with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
   for i,_ in enumerate(pool.map(fetch_range,enumerate(ranges)),1):
    if i%4==0 or i==len(ranges): print(f'Downloaded {i}/{len(ranges)} chunks',flush=True)
  with temp.open('wb') as out:
   for i,(_,_) in enumerate(ranges):
    with (parts/f'{i:04d}.part').open('rb') as segment: shutil.copyfileobj(segment,out,length=4*1024*1024)
  if temp.stat().st_size!=expected: raise RuntimeError('PBF size differs from Geofabrik Content-Length')
  temp.replace(PBF)
 meta['sha256']=sha256(PBF); meta['path']=str(PBF.relative_to(ROOT))
 return meta

class RoadExtractor(osmium.SimpleHandler):
 def __init__(self,state_geom,out_file,water_out,places_out):
  super().__init__(); self.state=state_geom; self.out=out_file; self.water_out=water_out
  self.places_out=places_out; self.intersecting_places=0
  self.total_highway_ways=0; self.intersecting_ways=0; self.invalid_or_missing_location=0; self.nodes_stored=0
  self.total_waterway_ways=0; self.intersecting_waterways=0; self.waterway_missing_locations=0
  self.out.write('{"type":"FeatureCollection","name":"uttarakhand_osm_road_ways","features":[\n')
  self.water_out.write('{"type":"FeatureCollection","name":"uttarakhand_osm_waterways","features":[\n')
  self.places_out.write('{"type":"FeatureCollection","name":"uttarakhand_osm_places","features":[\n')
 def node(self,n):
  place_type=n.tags.get('place')
  if place_type not in PLACE_TYPES:return
  name_en=n.tags.get('name:en')
  name=n.tags.get('name')
  if not (name_en or name) or not n.location.valid():return
  tags={'place':place_type,'name':name,'name:en':name_en}
  for key in ('name:hi','alt_name','official_name','population','wikidata'):
   value=n.tags.get(key)
   if value:tags[key]=value
  lon,lat=n.location.lon,n.location.lat
  feature=make_place_feature(n.id,tags,lon,lat,self.state)
  if feature is None:return
  if self.intersecting_places:self.places_out.write(',\n')
  self.places_out.write(json.dumps(feature,separators=(',',':')))
  self.intersecting_places+=1
 def way(self,w):
  tags={t.k:t.v for t in w.tags}
  highway=tags.get('highway'); waterway=tags.get('waterway')
  if not highway and not waterway:return
  if highway:self.total_highway_ways+=1
  if waterway:self.total_waterway_ways+=1
  coords=[]; ids=[]
  for n in w.nodes:
   if not n.location.valid():
    if highway:self.invalid_or_missing_location+=1
    if waterway:self.waterway_missing_locations+=1
    return
   coords.append((n.location.lon,n.location.lat)); ids.append(n.ref)
  if len(coords)<2:return
  try: line=LineString(coords)
  except Exception:
   if highway:self.invalid_or_missing_location+=1
   if waterway:self.waterway_missing_locations+=1
   return
  if line.is_empty or not line.is_valid or not line.intersects(self.state):return
  if highway:
   self.intersecting_ways+=1
   props={'osm_way_id':int(w.id),'osm_node_ids':ids,'highway':highway}
   for key in ('name','ref','surface','smoothness','tracktype','access','motor_vehicle','motorcar','oneway','junction','bridge','tunnel','maxspeed','lanes','service','hgv','foot','bicycle','ford','lit'):
    if key in tags:props[key]=tags[key]
   feature={'type':'Feature','id':f'way/{w.id}','properties':props,'geometry':{'type':'LineString','coordinates':coords}}
   if self.intersecting_ways>1:self.out.write(',\n')
   self.out.write(json.dumps(feature,separators=(',',':')))
  if waterway:
   self.intersecting_waterways+=1
   props={'osm_way_id':int(w.id),'osm_node_ids':ids,'waterway':waterway}
   for key in ('name','ref','intermittent','seasonal','boat','access','tunnel','bridge','layer','width','ford'):
    if key in tags:props[key]=tags[key]
   feature={'type':'Feature','id':f'way/{w.id}','properties':props,'geometry':{'type':'LineString','coordinates':coords}}
   if self.intersecting_waterways>1:self.water_out.write(',\n')
   self.water_out.write(json.dumps(feature,separators=(',',':')))

def main():
 ASSET_ROOT.mkdir(parents=True,exist_ok=True)
 MANIFEST.parent.mkdir(parents=True,exist_ok=True)
 meta=download(); state_fc=json.loads(STATE.read_text(encoding='utf-8')); state=shape(state_fc['features'][0]['geometry'])
 req=urllib.request.Request(REGION_URL,headers={'User-Agent':'SafeYatra-Uttarakhand/0.1'})
 region_bytes=urllib.request.urlopen(req,timeout=45).read(); REGION.parent.mkdir(parents=True,exist_ok=True)
 if not REGION.exists(): REGION.write_bytes(region_bytes)
 region=shape(json.loads(region_bytes)); region_coverage=state.intersection(region).area/state.area
 if region_coverage<0.99999: raise RuntimeError(f'Geofabrik Central Zone covers only {region_coverage:.6%} of Uttarakhand')
 INDEX.parent.mkdir(parents=True,exist_ok=True); tempout=OUT.with_suffix('.geojson.part'); tempout.parent.mkdir(parents=True,exist_ok=True)
 tempwater=WATER_OUT.with_suffix('.geojson.part')
 tempplaces=PLACES_OUT.with_suffix('.geojson.part')
 with tempout.open('w',encoding='utf-8',newline='') as out, tempwater.open('w',encoding='utf-8',newline='') as water_out, tempplaces.open('w',encoding='utf-8',newline='') as places_out:
  handler=RoadExtractor(state,out,water_out,places_out)
  idx=f'sparse_file_array,{INDEX}'
  print('Scanning PBF with disk-backed sparse node-location index; matching highway ways to state boundary.',flush=True)
  handler.apply_file(str(PBF),locations=True,idx=idx)
  out.write('\n]}'); water_out.write('\n]}'); places_out.write('\n]}')
 tempout.replace(OUT)
 tempwater.replace(WATER_OUT)
 tempplaces.replace(PLACES_OUT)
 m={'generated_utc':datetime.now(timezone.utc).isoformat(),'source':'OpenStreetMap contributors via Geofabrik Central Zone extract','source_url':meta['source_url'],'latest_url_alias':meta['latest_alias'],'source_license':'Open Database License 1.0 (ODbL); attribution and derived-database share-alike apply','attribution':'© OpenStreetMap contributors','region_outline_url':REGION_URL,'region_outline_sha256':hashlib.sha256(region_bytes).hexdigest(),'region_extent_coverage_of_state':region_coverage,'extract_last_modified':meta['last_modified'],'extract_etag':meta['etag'],'extract_bytes':meta['bytes'],'extract_sha256':meta['sha256'],'extract_path':meta['path'],'state_boundary_path':str(STATE.relative_to(ROOT)),'output_path':str(OUT.relative_to(ROOT)),'output_sha256':sha256(OUT),'output_bytes':OUT.stat().st_size,'output_feature_count':handler.intersecting_ways,'output_geometry':'full OSM way geometry for ways whose line intersects the state boundary (may extend beyond state at endpoints); source OSM node IDs retained for graph topology','places_output_path':str(PLACES_OUT.relative_to(ROOT)),'places_output_sha256':sha256(PLACES_OUT),'places_output_bytes':PLACES_OUT.stat().st_size,'places_feature_count':handler.intersecting_places,'places_included_types':sorted(PLACE_TYPES),'places_geometry':'named OSM place nodes inside the OSM-derived state boundary; no external geocoder results are cached','total_highway_ways_scanned':handler.total_highway_ways,'highway_ways_intersecting_state':handler.intersecting_ways,'ways_with_missing_locations':handler.invalid_or_missing_location,'waterway_output_path':str(WATER_OUT.relative_to(ROOT)),'waterway_output_sha256':sha256(WATER_OUT),'waterway_output_bytes':WATER_OUT.stat().st_size,'waterway_feature_count':handler.intersecting_waterways,'total_waterway_ways_scanned':handler.total_waterway_ways,'waterways_intersecting_state':handler.intersecting_waterways,'waterways_with_missing_locations':handler.waterway_missing_locations,'node_index':'sparse_file_array disk-backed','notes':'Road inclusion is based on OSM highway tags; this is not a completeness-certified government road inventory. Waterways are volunteered mapped features; missing OSM waterways are not equivalent to absence of rivers. Filter road access restrictions before driving routes.'}
 m['coordinate_reference_system']='EPSG:4326; GeoJSON longitude/latitude'
 MANIFEST.write_text(json.dumps(m,indent=2,ensure_ascii=False),encoding='utf-8')
 print(json.dumps({k:m[k] for k in ('extract_bytes','extract_last_modified','output_bytes','total_highway_ways_scanned','highway_ways_intersecting_state','ways_with_missing_locations','output_sha256','places_output_bytes','places_feature_count','places_output_sha256','waterway_output_bytes','total_waterway_ways_scanned','waterways_intersecting_state','waterways_with_missing_locations','waterway_output_sha256')},indent=2),flush=True)
if __name__=='__main__':
 if '--download-only' in sys.argv[1:]:
  print(json.dumps(download(),indent=2),flush=True)
 else:main()
