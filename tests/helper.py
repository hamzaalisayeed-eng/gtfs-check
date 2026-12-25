"""Shared fixtures: a small made-up feed that uses most of the spec, and ways to change it."""
import contextlib
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "gtfs-check", "scripts")
sys.path.insert(0, SCRIPTS)
sys.dont_write_bytecode = True
os.environ["GTFS_CHECK_NO_TIPS"] = "1"

import gtfs_check  # noqa: E402

TODAY = "2026-06-01"        # a Monday inside the feed

BASE = {
    "agency.txt": """agency_id,agency_name,agency_url,agency_timezone,agency_lang
A1,Example Transit,https://transit.example,America/Toronto,en
""",
    "stops.txt": """stop_id,stop_code,stop_name,stop_lat,stop_lon,zone_id,location_type,parent_station,level_id,platform_code
STN,,Central Station,43.6500,-79.3800,,1,,,
P1,101,Central Station Platform 1,43.6501,-79.3801,Z1,0,STN,L0,1
P2,102,Central Station Platform 2,43.6502,-79.3802,Z1,0,STN,L0,2
ENT,,Main Entrance,43.6503,-79.3800,,2,STN,L0,
NODE,,,,,,3,STN,L0,
S1,201,"Elm St, North Side",43.6600,-79.3800,Z1,0,,,
S2,202,Oak Ave,43.6700,-79.3800,Z2,0,,,
S3,203,Pine Rd,43.6800,-79.3800,Z2,0,,,
""",
    "routes.txt": """route_id,agency_id,route_short_name,route_long_name,route_type,route_color,route_text_color
R1,A1,1,Elm Line,3,FFD700,000000
R2,A1,2,Loop,3,,
""",
    "calendar.txt": """service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date
WK,1,1,1,1,1,0,0,20260504,20260828
WE,0,0,0,0,0,1,1,20260504,20260830
""",
    "calendar_dates.txt": """service_id,date,exception_type
WK,20260701,2
WE,20260701,1
XTRA,20260620,1
""",
    "shapes.txt": """shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence,shape_dist_traveled
SH1,43.6501,-79.3801,1,0
SH1,43.6700,-79.3800,2,2.2
SH1,43.6800,-79.3800,5,3.3
""",
    "trips.txt": """route_id,service_id,trip_id,trip_headsign,direction_id,block_id,shape_id
R1,WK,T1,Pine Rd,0,B1,SH1
R1,WK,T2,Central,1,B1,
R1,WE,T3,Pine Rd,0,,SH1
R1,WK,NIGHT,Pine Rd,0,,SH1
R2,WK,F1,Loop,0,,
R2,XTRA,X1,Loop,0,,
""",
    "stop_times.txt": """trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type,shape_dist_traveled,timepoint
T1,08:00:00,08:00:00,P1,1,0,1,0,1
T1,08:05:00,08:05:00,S1,2,,,1.1,1
T1,,,S2,3,,,2.2,0
T1,08:15:00,08:15:00,S3,4,1,0,3.3,1
T2,08:20:00,08:20:00,S3,1,,,,1
T2,08:35:00,08:35:00,P2,2,,,,1
T3,9:00:00,9:00:00,P1,10,,,,1
T3,9:15:00,9:16:00,S3,20,,,,1
NIGHT,24:30:00,24:30:00,P1,1,,,,1
NIGHT,25:10:00,25:10:00,S3,2,,,,1
F1,10:00:00,10:00:00,P1,1,,,,1
F1,10:10:00,10:10:00,S1,2,,,,1
F1,10:20:00,10:20:00,P1,3,,,,1
X1,12:00:00,12:00:00,P1,1,,,,1
X1,12:10:00,12:10:00,S1,2,,,,1
""",
    "frequencies.txt": """trip_id,start_time,end_time,headway_secs,exact_times
F1,06:00:00,07:00:00,1200,1
F1,07:00:00,08:00:00,600,0
""",
    "transfers.txt": """from_stop_id,to_stop_id,transfer_type,min_transfer_time
P1,P2,2,120
STN,S1,0,
""",
    "levels.txt": "level_id,level_index,level_name\nL0,0,Street\n",
    "pathways.txt": """pathway_id,from_stop_id,to_stop_id,pathway_mode,is_bidirectional
W1,ENT,NODE,1,1
W2,NODE,P1,1,1
W3,NODE,P2,5,1
""",
    "fare_attributes.txt": """fare_id,price,currency_type,payment_method,transfers,agency_id
F_ALL,3.25,CAD,0,,A1
F_Z2,4.00,CAD,0,0,A1
F_R2,2.00,CAD,1,1,A1
""",
    "fare_rules.txt": """fare_id,route_id,origin_id,destination_id,contains_id
F_ALL,,Z1,Z1,
F_Z2,,,,Z1
F_Z2,,,,Z2
F_R2,R2,,,
""",
    "feed_info.txt": """feed_publisher_name,feed_publisher_url,feed_lang,feed_start_date,feed_end_date,feed_version
Example,https://transit.example,en,20260504,20260830,v1
""",
    "translations.txt": """table_name,field_name,language,translation,record_id,record_sub_id,field_value
stops,stop_name,fr,Gare Centrale,STN,,
stop_times,stop_headsign,fr,Pin,T1,1,
routes,route_long_name,fr,Ligne Orme,,,Elm Line
""",
    "attributions.txt": "organization_name,is_producer,route_id\nExample,1,R1\n",
    "notices.txt": "notice_id,display_text\nN1,Runs late on event days\nN2,Second notice\n",
    "trip_segments.txt": "trip_segment_id,trip_id,from_stop_sequence,to_stop_sequence\nG1,T1,1,2\n",
    "notice_assignments.txt": "notice_id,table_name,record_id\nN1,trip_segments,G1\nN2,routes,R2\n",
}

FLEX = {
    "trips.txt": "R2,WK,DR1,On demand,0,,\n",
    "stop_times.txt": None,     # filled in by flex_feed
}


def flex_feed():
    """BASE plus an on-demand trip with a zone, a stop group and a booking rule."""
    f = dict(BASE)
    f["trips.txt"] += FLEX["trips.txt"]
    head, rest = f["stop_times.txt"].split("\n", 1)
    extra = ",location_group_id,location_id,start_pickup_drop_off_window,end_pickup_drop_off_window,pickup_booking_rule_id"
    f["stop_times.txt"] = head + extra + "\n" + "".join(ln + ",,,,,\n" for ln in rest.splitlines()) + (
        "DR1,,,,1,2,1,,,,ZONE,09:00:00,17:00:00,BR\nDR1,,,,2,1,2,,,GRP,,09:00:00,17:00:00,\n")
    f["location_groups.txt"] = "location_group_id,location_group_name\nGRP,Village\n"
    f["location_group_stops.txt"] = "location_group_id,stop_id\nGRP,S2\nGRP,S3\n"
    f["booking_rules.txt"] = ("booking_rule_id,booking_type,prior_notice_duration_min,prior_notice_last_day,"
                              "prior_notice_last_time\nBR,1,60,,\nBR2,2,,1,17:00:00\n")
    f["locations.geojson"] = json.dumps({"type": "FeatureCollection", "features": [{
        "type": "Feature", "id": "ZONE", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [
            [[-79.4, 43.6], [-79.3, 43.6], [-79.3, 43.7], [-79.4, 43.6]]]}}]})
    return f


def edit(file, old, new, feed=None):
    """A copy of the feed with one exact, unique replacement."""
    f = dict(feed or BASE)
    assert f[file].count(old) == 1, "%r occurs %d times in %s" % (old, f[file].count(old), file)
    f[file] = f[file].replace(old, new)
    return f


def tzif(rule, std, dst, std_name, dst_name):
    """A minimal time zone file that follows a POSIX rule, so DST tests need no tz database."""
    names = (std_name + "\0" + dst_name + "\0").encode()

    def block(size):
        kinds = struct.pack(">iBB", std, 0, 0) + struct.pack(">iBB", dst, 1, len(std_name) + 1)
        when = struct.pack(">i" if size == 4 else ">q", 0)
        return b"TZif2" + b"\0" * 15 + struct.pack(">6l", 0, 0, 0, 1, 2, len(names)) + when + b"\0" + kinds + names
    return block(4) + block(8) + b"\n" + rule.encode() + b"\n"


class FeedCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="gtfs-check-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.n = 0

    def zones(self):
        """Use our own zones, from the published US/Canada rule since 2007. New_York is one that get_zone probes for."""
        import zoneinfo
        base = os.path.join(self.dir, "tz")
        os.makedirs(os.path.join(base, "America"))
        for city, h, a, b in (("Toronto", 5, "EST", "EDT"), ("New_York", 5, "EST", "EDT"),
                              ("Chicago", 6, "CST", "CDT"), ("Vancouver", 8, "PST", "PDT")):
            with open(os.path.join(base, "America", city), "wb") as f:
                f.write(tzif("%s%d%s,M3.2.0,M11.1.0" % (a, h, b), -h * 3600, 3600 - h * 3600, a, b))
        old = zoneinfo.TZPATH
        zoneinfo.reset_tzpath(to=[base])
        zoneinfo.ZoneInfo.clear_cache()

        def undo():
            zoneinfo.reset_tzpath(to=list(old))
            zoneinfo.ZoneInfo.clear_cache()
        self.addCleanup(undo)

    def zip(self, files, name=None):
        self.n += 1
        path = os.path.join(self.dir, name or "feed%d.zip" % self.n)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for n, text in files.items():
                z.writestr(n, text)
        return path

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = gtfs_check.main([str(a) for a in args])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def json(self, *args, code=0):
        got, out, err = self.run_cli(*args, "--json")
        if code is not None:
            self.assertEqual(got, code, err + out[:2000])
        return json.loads(out)

    def codes(self, files, today=TODAY, info=True):
        path = files if isinstance(files, str) else self.zip(files)
        d = self.json("check", path, "--today", today, code=None)
        self.last = d
        return sorted({f["code"] for f in d["findings"] if info or f["severity"] != "info"})
