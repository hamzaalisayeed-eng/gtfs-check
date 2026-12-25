"""The GTFS Schedule tables: field names, presence and types.

Taken from the GTFS Schedule reference in github.com/google/transit, commit 2a1c0ea5b242 (2026-12-17).

One field per line: name, presence mark, type. "!" means a value is required in every row, "?" that the column is
required but may be empty; conditional rules live in gtfs_rules.py. ">a:b|c:d" is a reference to a.txt field b, or
c.txt field d.
"""
REVISION = "2026-12-17 (google/transit 2a1c0ea5b242)"

PRIMARY_KEY = {
    "agency.txt": ("agency_id",),
    "stops.txt": ("stop_id",),
    "routes.txt": ("route_id",),
    "trips.txt": ("trip_id",),
    "stop_times.txt": ("trip_id", "stop_sequence"),
    "calendar.txt": ("service_id",),
    "calendar_dates.txt": ("service_id", "date"),
    "fare_attributes.txt": ("fare_id",),
    "fare_rules.txt": (),
    "timeframes.txt": (),
    "rider_categories.txt": ("rider_category_id",),
    "fare_media.txt": ("fare_media_id",),
    "fare_products.txt": ("fare_product_id", "rider_category_id", "fare_media_id"),
    "fare_leg_rules.txt": ("network_id", "from_area_id", "to_area_id", "from_timeframe_group_id", "to_timeframe_group_id", "fare_product_id"),
    "fare_leg_join_rules.txt": ("from_network_id", "to_network_id", "from_stop_id", "to_stop_id"),
    "fare_transfer_rules.txt": ("from_leg_group_id", "to_leg_group_id", "fare_product_id", "transfer_count", "duration_limit"),
    "areas.txt": ("area_id",),
    "stop_areas.txt": (),
    "networks.txt": ("network_id",),
    "route_networks.txt": ("route_id",),
    "shapes.txt": ("shape_id", "shape_pt_sequence"),
    "frequencies.txt": ("trip_id", "start_time"),
    "transfers.txt": ("from_stop_id", "to_stop_id", "from_trip_id", "to_trip_id", "from_route_id", "to_route_id"),
    "pathways.txt": ("pathway_id",),
    "levels.txt": ("level_id",),
    "location_groups.txt": ("location_group_id",),
    "location_group_stops.txt": (),
    "booking_rules.txt": ("booking_rule_id",),
    "notices.txt": ("notice_id",),
    "notice_assignments.txt": (),
    "trip_segments.txt": ("trip_segment_id",),
    "translations.txt": ("table_name", "field_name", "language", "record_id", "record_sub_id", "field_value"),
    "feed_info.txt": (),
    "attributions.txt": ("attribution_id",),
    "licenses.txt": ("licensed_table_name",),
}   # an empty key means that whole rows must differ

_TABLES = {
    "agency.txt": """
        agency_id id
        agency_name! text
        agency_url! url
        agency_timezone! tz
        agency_lang lang
        agency_phone text
        agency_fare_url url
        agency_email email
        cemv_support enum=0,1,2""",
    "stops.txt": """
        stop_id! id
        stop_code text
        stop_name text
        tts_stop_name text
        stop_desc text
        stop_lat lat
        stop_lon lon
        zone_id id
        stop_url url
        location_type enum=0,1,2,3,4
        parent_station >stops:stop_id
        stop_timezone tz
        wheelchair_boarding enum=0,1,2
        level_id >levels:level_id
        platform_code text
        stop_access enum=0,1""",
    "routes.txt": """
        route_id! id
        agency_id >agency:agency_id
        route_short_name text
        route_long_name text
        route_desc text
        route_type! enum=0,1,2,3,4,5,6,7,11,12
        route_url url
        route_color color
        route_text_color color
        route_sort_order uint
        continuous_pickup enum=0,1,2,3
        continuous_drop_off enum=0,1,2,3
        network_id id
        cemv_support enum=0,1,2""",
    "trips.txt": """
        route_id! >routes:route_id
        service_id! >calendar:service_id|calendar_dates:service_id
        trip_id! id
        trip_headsign text
        trip_short_name text
        direction_id enum=0,1
        block_id id
        shape_id >shapes:shape_id
        wheelchair_accessible enum=0,1,2
        bikes_allowed enum=0,1,2
        cars_allowed enum=0,1,2
        safe_duration_factor float
        safe_duration_offset float""",
    "stop_times.txt": """
        trip_id! >trips:trip_id
        arrival_time time
        departure_time time
        stop_id >stops:stop_id
        location_group_id >location_groups:location_group_id
        location_id >locations:geojson
        stop_sequence! uint
        stop_headsign text
        start_pickup_drop_off_window time
        end_pickup_drop_off_window time
        pickup_type enum=0,1,2,3
        drop_off_type enum=0,1,2,3
        continuous_pickup enum=0,1,2,3
        continuous_drop_off enum=0,1,2,3
        shape_dist_traveled ufloat
        timepoint enum=0,1
        pickup_booking_rule_id >booking_rules:booking_rule_id
        drop_off_booking_rule_id >booking_rules:booking_rule_id""",
    "calendar.txt": """
        service_id! id
        monday! enum=0,1
        tuesday! enum=0,1
        wednesday! enum=0,1
        thursday! enum=0,1
        friday! enum=0,1
        saturday! enum=0,1
        sunday! enum=0,1
        start_date! date
        end_date! date""",
    "calendar_dates.txt": """
        service_id! id
        date! date
        exception_type! enum=1,2""",
    "fare_attributes.txt": """
        fare_id! id
        price! ufloat
        currency_type! cur
        payment_method! enum=0,1
        transfers? enum=0,1,2
        agency_id >agency:agency_id
        transfer_duration uint""",
    "fare_rules.txt": """
        fare_id! >fare_attributes:fare_id
        route_id >routes:route_id
        origin_id >stops:zone_id
        destination_id >stops:zone_id
        contains_id >stops:zone_id""",
    "timeframes.txt": """
        timeframe_group_id! id
        start_time time
        end_time time
        service_id! >calendar:service_id|calendar_dates:service_id""",
    "rider_categories.txt": """
        rider_category_id! id
        rider_category_name! text
        is_default_fare_category? enum=0,1
        eligibility_url url""",
    "fare_media.txt": """
        fare_media_id! id
        fare_media_name text
        fare_media_type! enum=0,1,2,3,4""",
    "fare_products.txt": """
        fare_product_id! id
        fare_product_name text
        rider_category_id >rider_categories:rider_category_id
        fare_media_id >fare_media:fare_media_id
        amount! float
        currency! cur""",
    "fare_leg_rules.txt": """
        leg_group_id id
        network_id >routes:network_id|networks:network_id
        from_area_id >areas:area_id
        to_area_id >areas:area_id
        from_timeframe_group_id >timeframes:timeframe_group_id
        to_timeframe_group_id >timeframes:timeframe_group_id
        fare_product_id! >fare_products:fare_product_id
        rule_priority uint""",
    "fare_leg_join_rules.txt": """
        from_network_id! >routes:network_id|networks:network_id
        to_network_id! >routes:network_id|networks:network_id
        from_stop_id >stops:stop_id
        to_stop_id >stops:stop_id""",
    "fare_transfer_rules.txt": """
        from_leg_group_id >fare_leg_rules:leg_group_id
        to_leg_group_id >fare_leg_rules:leg_group_id
        transfer_count int
        duration_limit pint
        duration_limit_type enum=0,1,2,3
        fare_transfer_type! enum=0,1,2
        fare_product_id >fare_products:fare_product_id""",
    "areas.txt": """
        area_id! id
        area_name text""",
    "stop_areas.txt": """
        area_id! >areas:area_id
        stop_id! >stops:stop_id""",
    "networks.txt": """
        network_id! id
        network_name text""",
    "route_networks.txt": """
        network_id! >networks:network_id
        route_id! >routes:route_id""",
    "shapes.txt": """
        shape_id! id
        shape_pt_lat! lat
        shape_pt_lon! lon
        shape_pt_sequence! uint
        shape_dist_traveled ufloat""",
    "frequencies.txt": """
        trip_id! >trips:trip_id
        start_time! time
        end_time! time
        headway_secs! pint
        exact_times enum=0,1""",
    "transfers.txt": """
        from_stop_id >stops:stop_id
        to_stop_id >stops:stop_id
        from_route_id >routes:route_id
        to_route_id >routes:route_id
        from_trip_id >trips:trip_id
        to_trip_id >trips:trip_id
        transfer_type? enum=0,1,2,3,4,5
        min_transfer_time uint""",
    "pathways.txt": """
        pathway_id! id
        from_stop_id! >stops:stop_id
        to_stop_id! >stops:stop_id
        pathway_mode! enum=1,2,3,4,5,6,7
        is_bidirectional! enum=0,1
        length ufloat
        traversal_time pint
        stair_count int
        max_slope float
        min_width pfloat
        signposted_as text
        reversed_signposted_as text""",
    "levels.txt": """
        level_id! id
        level_index! float
        level_name text""",
    "location_groups.txt": """
        location_group_id! id
        location_group_name text""",
    "location_group_stops.txt": """
        location_group_id! >location_groups:location_group_id
        stop_id! >stops:stop_id""",
    "booking_rules.txt": """
        booking_rule_id! id
        booking_type! enum=0,1,2
        prior_notice_duration_min int
        prior_notice_duration_max int
        prior_notice_last_day int
        prior_notice_last_time time
        prior_notice_start_day int
        prior_notice_start_time time
        prior_notice_service_id >calendar:service_id|calendar_dates:service_id
        message text
        pickup_message text
        drop_off_message text
        phone_number text
        info_url url
        booking_url url""",
    "notices.txt": """
        notice_id! id
        display_text! text""",
    "notice_assignments.txt": """
        notice_id! >notices:notice_id
        table_name! enum=routes,trips,trip_segments
        record_id! id""",
    "trip_segments.txt": """
        trip_segment_id! id
        trip_id! >trips:trip_id
        from_stop_sequence! uint
        to_stop_sequence! uint""",
    "translations.txt": """
        table_name! text
        field_name! text
        language! lang
        translation! text
        record_id id
        record_sub_id id
        field_value text""",
    "feed_info.txt": """
        feed_publisher_name! text
        feed_publisher_url! url
        feed_lang! lang
        default_lang lang
        feed_start_date date
        feed_end_date date
        feed_version text
        feed_contact_email email
        feed_contact_url url""",
    "attributions.txt": """
        attribution_id id
        agency_id >agency:agency_id
        route_id >routes:route_id
        trip_id >trips:trip_id
        organization_name! text
        is_producer enum=0,1
        is_operator enum=0,1
        is_authority enum=0,1
        attribution_url url
        attribution_email email
        attribution_phone text""",
    "licenses.txt": """
        licensed_table_name text
        license_spdx_id text
        custom_license_url url""",
}


def _parse(text):
    out = []
    for ln in text.split("\n"):
        if ln.strip():
            name, kind = ln.split()
            mark = name[-1] if name[-1] in "!?" else ""
            out.append((name.rstrip("!?"), mark, kind))
    return out


FIELDS = {name: _parse(text) for name, text in _TABLES.items()}


def references(name):
    """[(field, [(file, field), ...])] for one file."""
    out = []
    for field, _, kind in FIELDS.get(name, ()):
        if kind[0] == ">":
            out.append((field, [(t.split(":")[0] + (".geojson" if t.endswith(":geojson") else ".txt"),
                                 t.split(":")[1]) for t in kind[1:].split("|")]))
    return out


REFERENCED = {target for name in FIELDS for _, targets in references(name) for target in targets}
# named by record_id in notice_assignments.txt and translations.txt
REFERENCED |= {("trip_segments.txt", "trip_segment_id"), ("attributions.txt", "attribution_id"), ("pathways.txt", "pathway_id"),
               ("notices.txt", "notice_id"), ("levels.txt", "level_id")}

CURRENCIES = frozenset("""
    AED AFN ALL AMD AOA ARS AUD AWG AZN BAM BBD BDT BHD BIF BMD BND BOB BOV BRL BSD BTN BWP BYN BZD CAD CDF CHE
    CHF CHW CLF CLP CNY COP COU CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF
    GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR
    LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN
    PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS
    TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW UZS VED VES VND VUV WST XAD XAF XAG XAU XBA XBB XBC
    XBD XCD XCG XDR XOF XPD XPF XPT XSU XTS XUA XXX YER ZAR ZMW ZWG
""".split())          # ISO 4217 active codes, December 2026
