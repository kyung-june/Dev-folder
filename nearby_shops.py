"""
nearby_shops.py
================

주소를 입력하면 해당 위치 반경 100m 내의 상가(상가/점포/사무실) 매물 정보를
네이버 부동산(new.land.naver.com) 데이터를 이용해 수집하고 그래프로 시각화합니다.

사용 예시:
    python nearby_shops.py "서울특별시 강남구 테헤란로 152"
    python nearby_shops.py "서울 마포구 양화로 45" --radius 100 --out result

동작 방식:
    1) 네이버 부동산 검색 API로 주소를 좌표(위도/경도)와 법정동코드(cortarNo)로 변환
    2) 해당 지역의 상가 매물 목록을 페이지 단위로 수집
    3) 입력 좌표 기준 하버사인(haversine) 거리로 반경 N m 이내만 필터링
    4) matplotlib 으로 거래유형/가격/면적 분포 그래프 생성 (PNG 저장)

주의:
    네이버 부동산은 공식 공개 API가 아니므로 일부 엔드포인트는 인증 토큰을 요구합니다.
    토큰이 필요하면 환경변수 NAVER_LAND_TOKEN 으로 전달하세요. (아래 README 참고)
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Optional

import requests

# matplotlib 은 그래프 생성 시에만 import (헤드리스 환경 대비 Agg 백엔드 사용)
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager, rcParams


# ---------------------------------------------------------------------------
# 설정
# ---------------------------------------------------------------------------

BASE = "https://new.land.naver.com/api"

# 상가 관련 매물 타입 코드
#   SG  : 상가
#   SMS : 사무실
#   GM  : 건물
#   GJCG: 공장/창고
REAL_ESTATE_TYPES = "SG:SMS:GM:GJCG"

# 브라우저처럼 보이게 하는 기본 헤더
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://new.land.naver.com/",
}


# ---------------------------------------------------------------------------
# 데이터 모델
# ---------------------------------------------------------------------------

@dataclass
class Shop:
    """상가 매물 1건"""
    name: str
    trade_type: str          # 매매 / 전세 / 월세 / 단기임대
    real_estate_type: str    # 상가 / 사무실 ...
    deal_price: int          # 매매가 또는 보증금 (만원)
    rent_price: int          # 월세 (만원), 없으면 0
    area_m2: float           # 전용/계약 면적 (제곱미터)
    lat: float
    lng: float
    distance_m: float = 0.0  # 입력 주소로부터의 거리 (m)
    raw: dict = field(default_factory=dict, repr=False)


# ---------------------------------------------------------------------------
# 거리 계산
# ---------------------------------------------------------------------------

def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """두 좌표 사이의 거리를 미터 단위로 반환"""
    r = 6_371_000.0  # 지구 반지름(m)
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    )
    return 2 * r * math.asin(math.sqrt(a))


# ---------------------------------------------------------------------------
# 가격 파싱  ("1억 2,000" 같은 문자열 -> 만원 단위 정수)
# ---------------------------------------------------------------------------

def parse_price(text: Optional[str]) -> int:
    """네이버 부동산 가격 문자열을 만원 단위 정수로 변환"""
    if not text:
        return 0
    text = str(text).replace(",", "").replace(" ", "").strip()
    if not text:
        return 0
    total = 0
    if "억" in text:
        eok, _, rest = text.partition("억")
        try:
            total += int(float(eok)) * 10_000  # 1억 = 10,000만원
        except ValueError:
            pass
        text = rest
    if text:
        try:
            total += int(float(text))
        except ValueError:
            pass
    return total


# ---------------------------------------------------------------------------
# 네이버 부동산 클라이언트
# ---------------------------------------------------------------------------

class NaverLand:
    def __init__(self, token: Optional[str] = None):
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)
        # 초기 쿠키 확보
        try:
            self.session.get("https://new.land.naver.com/", timeout=10)
        except requests.RequestException:
            pass
        if token:
            self.session.headers["Authorization"] = (
                token if token.lower().startswith("bearer") else f"Bearer {token}"
            )

    def _get(self, path: str, params: dict) -> dict:
        url = f"{BASE}/{path}"
        for attempt in range(4):
            try:
                resp = self.session.get(url, params=params, timeout=15)
                if resp.status_code == 401:
                    raise PermissionError(
                        "네이버 부동산 인증(401) 실패 — 환경변수 NAVER_LAND_TOKEN 을 "
                        "설정해야 합니다. (README 의 '토큰 얻는 법' 참고)"
                    )
                resp.raise_for_status()
                return resp.json()
            except requests.RequestException as e:
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)
        return {}

    def search_location(self, keyword: str) -> tuple[float, float, str]:
        """주소/키워드를 좌표와 법정동코드로 변환"""
        data = self._get("search", {"keyword": keyword})
        results = data.get("addresses") or data.get("regions") or []
        if not results:
            # search API 응답 형태가 다른 경우 대비
            if isinstance(data, dict) and data.get("lat"):
                return float(data["lat"]), float(data["lng"]), data.get("cortarNo", "")
            raise ValueError(f"'{keyword}' 에 대한 검색 결과를 찾지 못했습니다.")
        top = results[0]
        lat = float(top.get("lat") or top.get("latitude"))
        lng = float(top.get("lng") or top.get("lon") or top.get("longitude"))
        cortar = top.get("cortarNo") or top.get("cortarNumber") or ""
        return lat, lng, cortar

    def fetch_articles(self, cortar_no: str, max_pages: int = 10) -> list[dict]:
        """법정동코드 기준 상가 매물 목록 수집 (페이지네이션)"""
        articles: list[dict] = []
        for page in range(1, max_pages + 1):
            params = {
                "cortarNo": cortar_no,
                "realEstateType": REAL_ESTATE_TYPES,
                "tradeType": "",
                "order": "rank",
                "page": page,
                "priceType": "RETAIL",
            }
            data = self._get("articles", params)
            page_list = data.get("articleList", [])
            articles.extend(page_list)
            if not data.get("isMoreData"):
                break
            time.sleep(0.3)
        return articles


# ---------------------------------------------------------------------------
# 매물 정규화
# ---------------------------------------------------------------------------

def to_shop(a: dict) -> Optional[Shop]:
    """네이버 article dict -> Shop. 좌표가 없으면 None."""
    lat = a.get("latitude") or a.get("lat")
    lng = a.get("longitude") or a.get("lng")
    if lat is None or lng is None:
        return None
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None

    area = a.get("area2") or a.get("area1") or a.get("spc2") or a.get("spc1") or 0
    try:
        area = float(area)
    except (TypeError, ValueError):
        area = 0.0

    return Shop(
        name=a.get("articleName") or a.get("realEstateTypeName") or "상가",
        trade_type=a.get("tradeTypeName") or a.get("tradTpNm") or "",
        real_estate_type=a.get("realEstateTypeName") or a.get("rletTpNm") or "",
        deal_price=parse_price(a.get("dealOrWarrantPrc") or a.get("prc")),
        rent_price=parse_price(a.get("rentPrc") or a.get("rentPrc")),
        area_m2=area,
        lat=lat,
        lng=lng,
        raw=a,
    )


# ---------------------------------------------------------------------------
# 그래프 생성
# ---------------------------------------------------------------------------

def setup_korean_font() -> None:
    """사용 가능한 한글 폰트를 matplotlib 에 설정"""
    candidates = [
        "NanumGothic", "Malgun Gothic", "AppleGothic",
        "Noto Sans CJK KR", "Noto Sans KR", "UnDotum",
    ]
    available = {f.name for f in font_manager.fontManager.ttflist}
    for name in candidates:
        if name in available:
            rcParams["font.family"] = name
            break
    rcParams["axes.unicode_minus"] = False


def make_graphs(shops: list[Shop], address: str, radius: int, out_prefix: str) -> str:
    """수집된 상가 정보를 4분할 그래프로 그려 PNG 저장"""
    setup_korean_font()

    fig, axes = plt.subplots(2, 2, figsize=(14, 10))
    fig.suptitle(
        f"'{address}' 반경 {radius}m 상가 매물 분석 (총 {len(shops)}건)",
        fontsize=15, fontweight="bold",
    )

    # 1) 거래유형별 매물 수
    ax = axes[0][0]
    from collections import Counter
    trade_counts = Counter(s.trade_type or "기타" for s in shops)
    if trade_counts:
        ax.bar(list(trade_counts.keys()), list(trade_counts.values()),
               color="#2E86DE")
        for i, v in enumerate(trade_counts.values()):
            ax.text(i, v, str(v), ha="center", va="bottom")
    ax.set_title("거래유형별 매물 수")
    ax.set_ylabel("매물 수")

    # 2) 부동산 종류별 매물 수
    ax = axes[0][1]
    type_counts = Counter(s.real_estate_type or "기타" for s in shops)
    if type_counts:
        ax.bar(list(type_counts.keys()), list(type_counts.values()),
               color="#27AE60")
        for i, v in enumerate(type_counts.values()):
            ax.text(i, v, str(v), ha="center", va="bottom")
    ax.set_title("부동산 종류별 매물 수")
    ax.set_ylabel("매물 수")

    # 3) 월세 매물의 보증금/월세 분포
    ax = axes[1][0]
    rents = [s for s in shops if s.trade_type == "월세" and s.rent_price > 0]
    if rents:
        ax.scatter([s.deal_price for s in rents],
                   [s.rent_price for s in rents],
                   alpha=0.6, color="#E67E22")
        ax.set_xlabel("보증금 (만원)")
        ax.set_ylabel("월세 (만원)")
    else:
        ax.text(0.5, 0.5, "월세 매물 없음", ha="center", va="center")
    ax.set_title("월세 매물: 보증금 vs 월세")

    # 4) 면적 분포 히스토그램
    ax = axes[1][1]
    areas = [s.area_m2 for s in shops if s.area_m2 > 0]
    if areas:
        ax.hist(areas, bins=min(15, len(areas)), color="#8E44AD",
                edgecolor="white")
        ax.set_xlabel("면적 (㎡)")
        ax.set_ylabel("매물 수")
    else:
        ax.text(0.5, 0.5, "면적 정보 없음", ha="center", va="center")
    ax.set_title("면적 분포")

    plt.tight_layout(rect=[0, 0, 1, 0.96])
    path = f"{out_prefix}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


# ---------------------------------------------------------------------------
# 요약 출력
# ---------------------------------------------------------------------------

def print_summary(shops: list[Shop], address: str, radius: int) -> None:
    print(f"\n=== '{address}' 반경 {radius}m 상가 매물 요약 ===")
    print(f"총 매물 수: {len(shops)}건\n")
    if not shops:
        print("해당 반경 내에 수집된 상가 매물이 없습니다.")
        return
    print(f"{'거리(m)':>7}  {'종류':<8} {'거래':<6} {'면적(㎡)':>8}  {'가격(만원)':>10}  매물명")
    print("-" * 70)
    for s in sorted(shops, key=lambda x: x.distance_m):
        price = (f"{s.deal_price:,}/{s.rent_price:,}"
                 if s.rent_price else f"{s.deal_price:,}")
        print(f"{s.distance_m:7.0f}  {s.real_estate_type:<8} {s.trade_type:<6} "
              f"{s.area_m2:8.1f}  {price:>10}  {s.name}")


# ---------------------------------------------------------------------------
# 메인
# ---------------------------------------------------------------------------

def run(address: str, radius: int, out_prefix: str, max_pages: int) -> None:
    token = os.environ.get("NAVER_LAND_TOKEN")
    client = NaverLand(token=token)

    print(f"[1/4] 주소 검색: {address}")
    lat, lng, cortar = client.search_location(address)
    print(f"      -> 좌표 ({lat:.6f}, {lng:.6f}), 법정동코드 {cortar or '(없음)'}")
    if not cortar:
        raise ValueError("법정동코드를 찾지 못해 매물을 조회할 수 없습니다.")

    print(f"[2/4] 상가 매물 수집 중...")
    raw_articles = client.fetch_articles(cortar, max_pages=max_pages)
    print(f"      -> {len(raw_articles)}건 수집")

    print(f"[3/4] 반경 {radius}m 필터링 중...")
    shops: list[Shop] = []
    for a in raw_articles:
        shop = to_shop(a)
        if shop is None:
            continue
        shop.distance_m = haversine_m(lat, lng, shop.lat, shop.lng)
        if shop.distance_m <= radius:
            shops.append(shop)
    print(f"      -> 반경 내 {len(shops)}건")

    print_summary(shops, address, radius)

    print(f"\n[4/4] 그래프 생성 중...")
    path = make_graphs(shops, address, radius, out_prefix)
    print(f"      -> 저장 완료: {path}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="주소 반경 N m 내의 상가 정보를 네이버 부동산으로 조회해 그래프로 표시"
    )
    parser.add_argument("address", help="조회할 주소 (예: '서울 강남구 테헤란로 152')")
    parser.add_argument("--radius", type=int, default=100, help="반경(m), 기본 100")
    parser.add_argument("--out", default="nearby_shops_result",
                        help="결과 PNG 파일 접두어")
    parser.add_argument("--max-pages", type=int, default=10,
                        help="매물 수집 최대 페이지 수, 기본 10")
    args = parser.parse_args()

    try:
        run(args.address, args.radius, args.out, args.max_pages)
    except (ValueError, PermissionError) as e:
        print(f"\n[오류] {e}", file=sys.stderr)
        return 1
    except requests.RequestException as e:
        print(f"\n[네트워크 오류] {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
