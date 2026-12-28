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

/// 가짜로 찾을 수 있는 24곳. 실제로는 역은 수도권, 건물은 서울에서 찾는다(12-25 결정).
final fakePlaces = [
  for (final MapEntry(key: name, value: district) in _stations.entries)
    Place(name, '지하철역 · $district'),
  const Place('강남 예시타워', '건물(가상) · 강남구 역삼동'),
  const Place('여의도 예시빌딩', '건물(가상) · 영등포구 여의도동'),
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
