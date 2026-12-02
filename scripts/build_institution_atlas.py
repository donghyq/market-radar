"""Build the offline dashboard atlas from Natural Earth 5.1.2 and GeoNames cities15000."""
import io
import json
import math
import sys
import urllib.request
import zipfile
from pathlib import Path

NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_50m_admin_1_states_provinces.geojson"
WORLD = NE.replace("50m_admin_1_states_provinces", "50m_admin_0_countries")
GN = "https://download.geonames.org/export/dump/cities15000.zip"
NBS = "https://www.stats.gov.cn/xxgk/jd/sjjd2020/202303/t20230316_1937302.html"
CHINA = "https://geo.datav.aliyun.com/areas_v3/bound/100000_full.json"
CHINA_REFERENCE = "http://bzdt.ch.mnr.gov.cn/browse.html?picId=4o28b0625501ad13015501ad2bfc2187"
CHINA_CODES = {
    11:"CN-BJ", 12:"CN-TJ", 13:"CN-HE", 14:"CN-SX", 15:"CN-NM", 21:"CN-LN", 22:"CN-JL", 23:"CN-HL",
    31:"CN-SH", 32:"CN-JS", 33:"CN-ZJ", 34:"CN-AH", 35:"CN-FJ", 36:"CN-JX", 37:"CN-SD", 41:"CN-HA",
    42:"CN-HB", 43:"CN-HN", 44:"CN-GD", 45:"CN-GX", 46:"CN-HI", 50:"CN-CQ", 51:"CN-SC", 52:"CN-GZ",
    53:"CN-YN", 54:"CN-XZ", 61:"CN-SN", 62:"CN-GS", 63:"CN-QH", 64:"CN-NX", 65:"CN-XJ", 71:"TW", 81:"HK", 82:"MO",
}
TIERS = [
    "北京 上海 广州 深圳",
    "天津 石家庄 太原 呼和浩特 沈阳 大连 长春 哈尔滨 南京 杭州 宁波 合肥 福州 厦门 南昌 济南 青岛 郑州 武汉 长沙 南宁 海口 重庆 成都 贵阳 昆明 西安 兰州 西宁 银川 乌鲁木齐",
    "唐山 秦皇岛 包头 丹东 锦州 吉林 牡丹江 无锡 徐州 扬州 温州 金华 蚌埠 安庆 泉州 九江 赣州 烟台 济宁 洛阳 平顶山 宜昌 襄阳 岳阳 常德 韶关 湛江 惠州 桂林 北海 三亚 泸州 南充 遵义 大理",
]


def simplify(points, tolerance=.43):
    if len(points) < 3:
        return points
    (ax, ay), (bx, by) = points[0], points[-1]
    dx, dy = bx-ax, by-ay
    def distance(p):
        x, y = p
        t = max(0, min(1, ((x-ax)*dx+(y-ay)*dy)/(dx*dx+dy*dy or 1)))
        return math.hypot(x-ax-t*dx, y-ay-t*dy)
    i = max(range(1, len(points)-1), key=lambda i: distance(points[i]))
    if distance(points[i]) <= tolerance:
        return [points[0], points[-1]]
    return simplify(points[:i+1], tolerance)[:-1] + simplify(points[i:], tolerance)


def projection(lon, lat, code):
    # Equirectangular with regional standard parallels and separate AK/HI insets.
    if code == "US-AK":
        lon = (lon+154+180) % 360 - 180
        return 55+lon*1.6, 253-(lat-60)*3.1
    if code == "US-HI":
        return 136+(lon+157)*4.8, 266-(lat-20)*5.2
    if code.startswith("US"):
        return (lon+125)*7.0+25, (50-lat)*8.7+24
    return (lon-73)*7.15+17, (54-lat)*7.4+12


def build(boundaries, places):
    atlas = {"regions": [], "cities": [], "tierSource": NBS, "boundarySource": NE, "citySource": "https://www.geonames.org/"}
    for f in boundaries["features"]:
        props = f["properties"]
        if props["adm0_a3"] not in ("CHN", "USA"):
            continue
        code = props["iso_3166_2"]
        polys = f["geometry"]["coordinates"]
        if f["geometry"]["type"] == "Polygon":
            polys = [polys]
        paths = []
        for poly in polys:
            for ring in poly:
                pts = simplify([projection(x,y,code) for x,y in ring])
                if len(pts) > 3:
                    paths.append("M" + "L".join(f"{x:.1f},{y:.1f}" for x,y in pts[:-1]) + "Z")
        atlas["regions"].append(dict(code=code,name=props["name_zh"],en=props["name"],path="".join(paths)))
    tiers = {city:n for n, group in enumerate(TIERS,1) for city in group.split()}
    names = set(tiers) | set("东莞 佛山 珠海 中山 南通 常州 嘉兴 绍兴 昆山 绵阳 株洲 芜湖 廊坊 淮安 保定 镇江".split())
    us = {"New York City":"纽约", "Pittsburgh":"匹兹堡", "San Francisco":"旧金山", "Seattle":"西雅图",
          "Los Angeles":"洛杉矶", "Austin":"奥斯汀", "Boston":"波士顿", "Cupertino":"库比蒂诺"}
    cities = {}
    for line in places.splitlines():
        _,name,_,alts,lat,lon,_,_,country,_,state,_,_,_,population,*_ = line.split("\t")
        if country not in ("CN","US"):
            continue
        candidates = ({s.removesuffix("市") for s in alts.split(",")} & names) if country=="CN" else ([us[name]] if name in us else [])
        for label in candidates:
            if label in cities and cities[label][0] >= int(population):
                continue
            x,y = projection(float(lon),float(lat),country)
            cities[label] = int(population),dict(name=label,en=name,country=country,tier=tiers.get(label,0),
                                                 x=round(x,1),y=round(y,1))
    if set(tiers)-cities.keys():
        raise ValueError("城市缺失 " + str(set(tiers)-cities.keys()))
    atlas["cities"] = [c for _,c in sorted(cities.values(),key=lambda item:item[1]["name"])]
    return atlas


def build_world(features):
    shapes, countries = [], {}
    for feature in features:
        p = feature["properties"]
        code = p["ISO_A2_EH"]
        polys = feature["geometry"]["coordinates"]
        if feature["geometry"]["type"] == "Polygon":
            polys = [polys]
        paths = []
        for poly in polys:
            for ring in poly:
                points = simplify([((lon+180)*2, (90-lat)*2) for lon, lat in ring], .35)
                if len(points) < 4:
                    points = [((lon+180)*2, (90-lat)*2) for lon, lat in ring]
                paths.append("M"+"L".join(f"{x:.1f},{y:.1f}" for x,y in points[:-1])+"Z")
        shape = dict(code=code if code != "-99" else "", name=p["NAME_ZH"], path="".join(paths))
        if code in ("HK", "MO", "TW"):
            regional = []
            for poly in polys:
                for ring in poly:
                    points = [projection(lon, lat, "CN") for lon, lat in ring]
                    simplified = simplify(points, .16)
                    outline = simplified if len(simplified) >= 4 else points
                    regional.append("M"+"L".join(f"{x:.1f},{y:.1f}" for x,y in outline[:-1])+"Z")
            shape["chinaPath"] = "".join(regional)
        shapes.append(shape)
        if code == "-99":
            continue
        aliases = countries.setdefault(code, [])
        for key in ("NAME_ZH", "NAME_EN", "ADMIN", "ISO_A3_EH", "FORMAL_EN", "NAME", "NAME_LONG"):
            alias = p.get(key)
            if alias and alias != "-99" and alias not in aliases:
                aliases.append(alias)
    return shapes, countries


def build_china(features, cities):
    alpha, beta = map(math.radians, (25, 47))
    tangent = lambda latitude: math.tan(math.pi / 4 + latitude / 2)
    exponent = math.log(math.cos(alpha)/math.cos(beta)) / math.log(tangent(beta)/tangent(alpha))
    scale = math.cos(alpha) * tangent(alpha)**exponent / exponent

    def project(lon, lat):
        radius = scale / tangent(math.radians(lat))**exponent
        angle = exponent * math.radians(lon-105)
        return radius*math.sin(angle), radius*math.cos(angle)

    regions = {}
    sea_islands = []
    for feature in features:
        props = feature["properties"]
        code = props["adcode"]
        key = code if code == "100000_JD" else CHINA_CODES[code//10000]
        geometry = feature["geometry"]
        polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
        rings = []
        for polygon in polygons:
            outline = polygon[0]
            # Keep Hainan island and its nearshore islands in the main map. Move the
            # offshore groups, including Dongsha in the Guangdong geometry, as whole polygons.
            offshore = (code == 460000 and (all(lat < 18 for _,lat in outline) or all(lon > 112 for lon,_ in outline)))
            dongsha = code == 440000 and all(115.75 < lon < 116.95 and 20 < lat < 21.2 for lon,lat in outline)
            destination = sea_islands if offshore or dongsha else rings
            destination.extend([project(x,y) for x,y in ring] for ring in polygon)
        regions[key] = props["name"], rings
    expected = {*CHINA_CODES.values(), "100000_JD"}
    if set(regions) != expected:
        raise ValueError(f"中国地图行政区或南海断续线数据不完整：{expected - regions.keys()}")
    _, sea_dashes = regions.pop("100000_JD")
    if not sea_islands or not sea_dashes:
        raise ValueError("南海诸岛附图数据不完整")
    points = [point for _, rings in regions.values() for ring in rings for point in ring]
    x0, x1 = min(x for x,_ in points), max(x for x,_ in points)
    y0, y1 = min(y for _,y in points), max(y for _,y in points)
    unit = 634 / (x1-x0)

    def pixel(x,y):
        return (x-x0)*unit+18, (y-y0)*unit+18

    def path(rings):
        paths = []
        for ring in rings:
            points = [pixel(x,y) for x,y in ring]
            outline = simplify(points, .25)
            if len(outline) < 4:
                outline = points
            paths.append("M"+"L".join(f"{x:.2f},{y:.2f}" for x,y in outline[:-1])+"Z")
        return "".join(paths)

    areas = [dict(code=code,name=name,path=path(rings)) for code,(name,rings) in regions.items()]
    city_points = {}
    for city in cities:
        if city["country"] == "CN":
            lon = (city["x"]-17)/7.15+73
            lat = 54-(city["y"]-12)/7.4
            city_points[city["name"]] = [round(v,2) for v in pixel(*project(lon,lat))]
    sea_points = [pixel(*point) for ring in sea_dashes + sea_islands for point in ring]
    sea_x0 = math.floor(min(x for x,_ in sea_points))-8
    sea_y0 = math.floor(min(y for _,y in sea_points))-26
    sea_x1 = math.ceil(max(x for x,_ in sea_points))+8
    sea_y1 = math.ceil(max(y for _,y in sea_points))+8
    sea = dict(viewBox=[sea_x0,sea_y0,sea_x1-sea_x0,sea_y1-sea_y0],
               islands=path(sea_islands), dashes=path(sea_dashes))
    return dict(width=670,height=math.ceil((y1-y0)*unit+36),source=CHINA,reference=CHINA_REFERENCE,
                regions=areas,sea=sea,cities=city_points)


if __name__ == "__main__" and sys.argv[1:2] == ["--china"]:
    raw = Path(sys.argv[2]).read_bytes() if len(sys.argv)>2 else urllib.request.urlopen(CHINA, timeout=30).read()
    dashboard = Path(__file__).resolve().with_name("dashboard")
    cities = json.loads((dashboard / "institution_atlas.json").read_text(encoding="utf-8"))["cities"]
    china = build_china(json.loads(raw)["features"], cities)
    (dashboard / "china_vector_map.json").write_text(json.dumps(china, ensure_ascii=False, separators=(",",":")), encoding="utf-8")
elif __name__ == "__main__" and sys.argv[1:2] == ["--world"]:
    raw = Path(sys.argv[2]).read_bytes() if len(sys.argv)>2 else urllib.request.urlopen(WORLD, timeout=30).read()
    shapes, countries = build_world(json.loads(raw)["features"])
    root = Path(__file__).resolve().parents[1]
    for path, data in (("scripts/dashboard/world_atlas.json", shapes), ("rules/institutions/countries.json", countries)):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
elif __name__ == "__main__":
    if len(sys.argv) == 3:
        raw, zipped = [Path(p).read_bytes() for p in sys.argv[1:]]
    else:
        raw = urllib.request.urlopen(NE, timeout=30).read()
        zipped = urllib.request.urlopen(GN, timeout=30).read()
    with zipfile.ZipFile(io.BytesIO(zipped)) as archive:
        atlas = build(json.loads(raw), archive.read("cities15000.txt").decode("utf-8"))
    target = Path(__file__).resolve().parent / "dashboard/institution_atlas.json"
    target.write_text(json.dumps(atlas, ensure_ascii=False, separators=(",",":")), encoding="utf-8")
