import '../models/conditions.dart';
import '../repositories.dart';

const _stations = {
  '강남역': '강남구', '여의도역': '영등포구', '시청역': '중구', //
  '홍대입구역': '마포구', '잠실역': '송파구', '성수역': '성동구',
  '서울역': '중구', '광화문역': '종로구', '종각역': '종로구',
  '을지로입구역': '중구', '강남구청역': '강남구', '역삼역': '강남구',
  '선릉역': '강남구', '삼성역': '강남구', '합정역': '마포구',
  '문정역': '송파구', '건대입구역': '광진구', '구로디지털단지역': '구로구',
  '가산디지털단지역': '금천구', '마곡역': '강서구', '마곡나루역': '강서구',
  '용산역': '용산구',
};

/// 지도 그림에서 구한 시험용 좌표. (경도, 위도)
const _coordinates = {
  '강남역': (127.028, 37.498),
  '여의도역': (126.924, 37.522),
  '시청역': (126.977, 37.565),
  '홍대입구역': (126.924, 37.557),
  '잠실역': (127.100, 37.514),
  '성수역': (127.056, 37.545),
  '서울역': (126.972, 37.555),
  '광화문역': (126.976, 37.572),
  '종각역': (126.983, 37.570),
  '을지로입구역': (126.982, 37.566),
  '강남구청역': (127.041, 37.517),
  '역삼역': (127.037, 37.501),
  '선릉역': (127.049, 37.505),
  '삼성역': (127.063, 37.509),
  '합정역': (126.915, 37.550),
  '문정역': (127.122, 37.486),
  '건대입구역': (127.069, 37.540),
  '구로디지털단지역': (126.902, 37.485),
  '가산디지털단지역': (126.882, 37.482),
  '마곡역': (126.825, 37.560),
  '마곡나루역': (126.827, 37.567),
  '용산역': (126.965, 37.530),
  '강남 예시타워': (127.036, 37.501),
  '여의도 예시빌딩': (126.929, 37.528),
};

Place _place(String name, String note) {
  final point = _coordinates[name]!;
  return Place(name, note, longitude: point.$1, latitude: point.$2);
}

/// 가짜로 찾을 수 있는 24곳. 실제로는 역은 수도권, 건물은 서울에서 찾는다(12-25 결정).
final fakePlaces = [
  for (final MapEntry(key: name, value: district) in _stations.entries)
    _place(name, '지하철역 · $district'),
  _place('강남 예시타워', '건물(가상) · 강남구 역삼동'),
  _place('여의도 예시빌딩', '건물(가상) · 영등포구 여의도동'),
];

class FakePlaceRepository implements PlaceRepository {
  const FakePlaceRepository();

  @override
  Future<List<Place>> search(String text) async {
    final query = compactPlaceName(text);
    return [
      for (final place in fakePlaces)
        if (compactPlaceName('${place.name}|${place.note}').contains(query))
          place,
    ].take(6).toList();
  }
}

String compactPlaceName(String text) => text.replaceAll(RegExp(r'\s+'), '');
