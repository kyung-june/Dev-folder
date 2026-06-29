# 주소 반경 상가 정보 그래프 (네이버 부동산)

특정 주소를 입력하면 그 주소 **반경 100m 이내의 상가/사무실 매물 정보**를
네이버 부동산(`new.land.naver.com`) 데이터로 수집해 **그래프(PNG)** 로 보여줍니다.

## 설치

```bash
pip install -r requirements.txt
```

## 사용법

```bash
python nearby_shops.py "서울특별시 강남구 테헤란로 152"
```

옵션:

```bash
python nearby_shops.py "서울 마포구 양화로 45" --radius 100 --out result --max-pages 10
```

| 옵션 | 설명 | 기본값 |
|------|------|--------|
| `address` | 조회할 주소 (필수) | - |
| `--radius` | 반경(m) | `100` |
| `--out` | 결과 PNG 파일 접두어 | `nearby_shops_result` |
| `--max-pages` | 매물 수집 최대 페이지 수 | `10` |

실행하면:
1. 콘솔에 반경 내 상가 매물 요약 표가 출력되고
2. `nearby_shops_result.png` 에 4종 그래프(거래유형/부동산종류/보증금-월세/면적분포)가 저장됩니다.

## 동작 원리

1. 네이버 부동산 검색 API로 주소 → 좌표(위도/경도) + 법정동코드 변환
2. 해당 지역 상가 매물 목록을 페이지 단위로 수집
3. 입력 좌표 기준 하버사인 거리로 **반경 100m 이내**만 필터링
4. matplotlib 으로 그래프 생성

## 인증 토큰 (필요 시)

네이버 부동산은 **공식 공개 API가 아니며**, 일부 엔드포인트는 인증 토큰(Bearer)을
요구합니다. `401` 오류가 나면 아래처럼 토큰을 환경변수로 전달하세요.

**토큰 얻는 법**
1. 크롬에서 https://new.land.naver.com 접속 후 아무 지역이나 검색
2. 개발자도구(F12) → Network 탭 → `articles` 같은 요청 클릭
3. Request Headers 의 `authorization: Bearer xxxxx...` 값을 복사

```bash
export NAVER_LAND_TOKEN="eyJhbGciOi...(복사한 토큰)"
python nearby_shops.py "서울 강남구 테헤란로 152"
```

## 한글 폰트

그래프 한글이 깨지면 한글 폰트를 설치하세요.

```bash
# Ubuntu/Debian
sudo apt-get install fonts-nanum
```

## 주의

- 네이버 부동산의 비공식 API를 이용하므로, 네이버 측 변경으로 동작이 달라질 수 있습니다.
- 개인 학습/참고용으로만 사용하고, 과도한 요청은 피하세요.
