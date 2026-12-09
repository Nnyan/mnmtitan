import json, glob, re, os, sys
for f in sorted(glob.glob('data/*/markers.json')) + ['data/markers.json']:
    zone = os.path.basename(os.path.dirname(f)) if 'data/markers' not in f.replace(os.sep, '/') else 'night-harbor'
    for m in json.load(open(f, encoding='utf8')):
        t = (m['name'] + ' ' + m.get('note', '')).lower()
        if re.search(r'(wizard|druid)s?.{0,12}(portal|exodus|port|spire|ring|landing)|^exodus|druid portal|teleport', t) or m['category'] == 'Teleporter':
            print(zone, '|', m['category'], '|', m['name'], '|', m.get('level'), '|', m['x'], m['y'], '|', m.get('note', '')[:110])
