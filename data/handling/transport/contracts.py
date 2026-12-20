"""Output contracts: namespaced source identities; no geography or routing assumptions."""
import pyarrow as pa

VERSION = "1.1.0"
DATASET = "transit_reference"
INPUTS = ("bus_stops", "bus_routes", "subway_stations", "bus_fare", "subway_fare")
S, I, F, B, D = pa.string(), pa.int64(), pa.float64(), pa.bool_(), pa.date32()
def schema(**fields):
    return pa.schema([pa.field("handled_record_id", S, nullable=False)] +
                     [pa.field(k, v) for k, v in fields.items()])

SCHEMAS = {
    "bus_stop_master": schema(stop_id=S, stop_name=S, mobile_stop_code=S, operator=S,
        city_code_raw=S, city_name=S, lat=F, lon=F, coordinate_status=S, reference_date=D,
        source_version=S, source_record_id=S, scope_status=S),
    "bus_route_master": schema(route_id=S, route_name=S, source_version=S, reference_period=S,
        stop_count=I, sequence_gap_count=I, name_status=S),
    "bus_route_node_master": schema(node_id=S, ars_id=S, stop_name=S, lat=F, lon=F,
        coordinate_status=S, source_version=S, reference_period=S, observation_count=I,
        attribute_variant_count=I, node_status=S, representative_record_id=S),
    "bus_route_stop": schema(route_key=S, route_node_key=S, stop_sequence=I,
        route_id=S, node_id=S, ars_id=S, stop_name=S, lat=F, lon=F, coordinate_status=S,
        source_record_id=S, reference_period=S, source_version=S),
    "bus_stop_crosswalk_candidate": schema(route_node_key=S, stop_key=S, node_id=S,
        national_stop_id=S, candidate_count=I, code_suffix_agrees=B, ars_agrees=B, name_agrees=B,
        distance_m=F, mapping_status=S, source_version_route=S, source_version_stop=S),
    "subway_line_master": schema(operator=S, line_name=S, station_record_count=I, source_version=S),
    "subway_station_master": schema(line_key=S, operator=S, line_name=S, station_code=S,
        station_name=S, station_name_en=S, lat=F, lon=F, coordinate_status=S, road_address=S,
        parcel_address=S, region_status=S, scope_status=S, opened_date=D, closed_date=D,
        reference_date=D, source_version=S, source_record_id=S, transfer_available_raw=S,
        transfer_lines_raw=S, up_distance_raw=S, down_distance_raw=S),
    "subway_transfer_declaration": schema(station_key=S, target_line_raw=S,
        transfer_available_raw=S, connection_status=S, source_record_id=S),
    "bus_base_fare": schema(region_name=S, transport_mode=S, passenger_type=S,
        card_fare_won=I, cash_fare_won=I, early_fare_won=I, effective_from=D,
        source_url=S, source_version=S, source_record_id=S, bus_type_code=S, rule_key=S,
        rule_link_status=S),
    "subway_fare_observation": schema(departure_station_code=S, departure_station_number=S,
        departure_station_name=S, arrival_station_code=S, arrival_station_number=S,
        arrival_station_name=S, departure_station_candidate_key=S, arrival_station_candidate_key=S,
        endpoint_status=S, distance_raw=S, distance_m=F, reference_date=D, adult_card_fare_won=I,
        adult_cash_fare_won=I, adult_additional_fare_won=I, adult_discount_fare_won=I,
        youth_card_fare_won=I, youth_cash_fare_won=I, youth_additional_fare_won=I,
        youth_discount_fare_won=I, child_card_fare_won=I, child_cash_fare_won=I,
        child_additional_fare_won=I, child_discount_fare_won=I, commuter_pass_fare_won=I,
        climate_card_ride_raw=S, climate_card_alight_raw=S, transfer_condition_raw=S,
        source_version=S, source_record_id=S, coverage_status=S),
}
