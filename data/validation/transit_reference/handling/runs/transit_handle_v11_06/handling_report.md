# 데이터 핸들링 결과서
- 데이터셋: transit_reference
- 실행 ID: transit_handle_v11_06
- 품질 상태: WARNING
- Lineage: 296,441건
- 서비스 활용 승인: PENDING
- bus_base_fare.parquet: 15건
- bus_fare_rule.parquet: 5건
- bus_route_master.parquet: 715건
- bus_route_node_master.parquet: 12,887건
- bus_route_stop.parquet: 41,831건
- bus_stop_crosswalk_candidate.parquet: 16,647건
- bus_stop_master.parquet: 17,082건
- integrated_transfer_rule.parquet: 2건
- seoul_bus_route_node_mapping.parquet: 12,887건
- seoul_bus_stop_master.parquet: 11,223건
- subway_fare_observation.parquet: 1건
- subway_line_master.parquet: 25건
- subway_station_master.parquet: 445건
- subway_transfer_declaration.parquet: 257건

## 미해결 사항
- All outputs staging-only, source rights/completeness and independent approval pending.
- National stop and Seoul node IDs are different; crosswalk candidates not confirmed.
- Rail transfer declarations are not traversable edges; scope review rows not service eligible.
- Rail OD fare sample only; no interpolation, current fare certification or route-based fare quote.
- Route IDs cannot determine fare type, and undisclosed rule effective dates remain NULL.
- No GTFS, travel time, administrative mapping or aggregation in this stage.
- Official Seoul stop mapping uses exact NODE_ID; coordinates beyond 50m or missing snapshot need review; river stops must not count as ordinary bus stops.