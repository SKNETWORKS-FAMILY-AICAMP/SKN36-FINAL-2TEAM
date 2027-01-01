from typing import Annotated

from pydantic import Field


# 원화 금액: 0 이상의 정수
Won = Annotated[
    int,
    Field(strict=True, ge=0),
]

# 잔여 예산 등 음수가 허용되는 금액
SignedWon = Annotated[
    int,
    Field(strict=True),
]

# 평가 점수: 0~100
Score = Annotated[
    float,
    Field(strict=True, ge=0, le=100, allow_inf_nan=False),
]

# 가중치 및 비율: 0~1
Weight = Annotated[
    float,
    Field(strict=True, ge=0, le=1, allow_inf_nan=False),
]

# 이동시간: 분
Minutes = Annotated[
    float,
    Field(strict=True, ge=0, allow_inf_nan=False),
]

# 이동거리: 미터
Meters = Annotated[
    float,
    Field(strict=True, ge=0, allow_inf_nan=False),
]

# 시설 수 및 거래 건수
Count = Annotated[
    int,
    Field(strict=True, ge=0),
]

# 행정동 코드: 10자리 숫자 문자열
AdminDongId = Annotated[
    str,
    Field(strict=True, pattern=r"^[0-9]{10}$"),
]

# WGS84 좌표
Latitude = Annotated[
    float,
    Field(strict=True, ge=-90, le=90, allow_inf_nan=False),
]

Longitude = Annotated[
    float,
    Field(strict=True, ge=-180, le=180, allow_inf_nan=False),
]

AreaSquareMeters = Annotated[
    float,
    Field(strict=True, gt=0, allow_inf_nan=False),
]

PositiveMinutes = Annotated[
    float,
    Field(strict=True, gt=0, allow_inf_nan=False),
]