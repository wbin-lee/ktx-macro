# KTX / SRT 취소표 자동 예약 매크로

코레일(KTX·새마을·무궁화 등)과 SRT의 **취소표(잔여석)** 를 주기적으로 조회하다가
조건에 맞는 좌석이 나오면 자동으로 예약을 잡아 주는 CLI 매크로입니다.

> ⚠️ **결제는 자동으로 하지 않습니다.** 예약(장바구니 선점)에 성공하면 알림을 띄울 뿐이며,
> 실제 결제는 사용자가 직접 코레일/SRT 앱·홈페이지에서 마감 시간(보통 10~20분) 안에 완료해야 합니다.

## 주요 기능

- **코레일 / SRT 양쪽 지원** — `--service` 옵션 하나로 전환 (`train_service.py`의 공통 추상화)
- **코레일 'MACRO ERROR' 우회** — `dynapath.py`가 DynaPath 토큰을 런타임 몽키패치로 생성
  (carpedm20/korail2 PR #54 로직 기반, 라이브러리 원본은 건드리지 않음)
- **차단 회피 동작**
  - 폴링 간격에 ±30% 지터 적용
  - 머신별 안정적인 랜덤 `device_id` 생성·캐시 (`~/.korail_macro_device_id`)
  - 매크로 탐지 시 자동 백오프, 세션 만료(P058) 예방용 주기적 재로그인
  - 연속 세션 만료 시 점증 쿨다운 (계정 차단 회피)
- **위장 응답 검증** — 예약 응답을 받은 뒤 서버 예약 목록과 대조해 실제 선점 여부 확인
- **텔레그램 알림** — 예약 성공 시 봇으로 푸시 (`telegram_alert.py`)
- **WSL 터미널 팝업** — 예약 성공 시 Windows 터미널 창을 최대화·포그라운드로 (`win_focus.py`)

## 요구 사항

- Python 3.10 이상 (타입 힌트 `int | None` 사용)
- 의존 패키지

```bash
pip install -r requirements.txt
# DynaPath 토큰 암호화(SID)에 필요 — requirements.txt에 없으면 별도 설치
pip install pycryptodome
```

`requirements.txt`:

```
korail2>=0.1.6
SRTrain>=1.0.0
```

> `dynapath.py`는 `pycryptodome`(`Crypto.Cipher`)을 사용합니다. 설치되어 있지 않으면 코레일 로그인 시 import 오류가 납니다.

## 설정 (.env)

스크립트 폴더에 `.env` 파일을 두면 실행 시 자동으로 환경변수로 로드됩니다.
(없으면 실행 중 ID/PW를 프롬프트로 물어봅니다.)

```dotenv
# 코레일 (--service ktx)
KORAIL_ID=your_korail_id
KORAIL_PW=your_korail_password

# SRT (--service srt)
SRT_ID=your_srt_id
SRT_PW=your_srt_password

# 텔레그램 알림 (선택)
TELEGRAM_BOT_TOKEN=123456:ABC-...
TELEGRAM_CHAT_ID=987654321

# 디바이스 ID 고정 (선택, 미지정 시 자동 생성·캐시)
KORAIL_DEVICE_ID=0123456789abcdef
```

> `.env`에는 로그인 정보가 평문으로 들어가므로 `.gitignore`에 이미 제외되어 있습니다. 절대 커밋하지 마세요.

## 사용법

### 코레일 (기본값)

```bash
python korail_macro.py --month 6 --day 15 --hour 9 --minute 0 \
    --dep 서울 --arr 부산 --seat general
```

### SRT

```bash
python korail_macro.py --service srt --month 6 --day 15 --hour 9 --minute 0 \
    --dep 수서 --arr 부산 --seat general
```

중단은 `Ctrl+C`.

## 옵션

| 옵션 | 기본값 | 설명 |
|------|--------|------|
| `--service` | `ktx` | `ktx`=코레일, `srt`=SR |
| `--month` / `--day` / `--hour` / `--minute` | (필수) | 출발 일시 |
| `--dep` / `--arr` | (필수) | 출발지 / 도착지 (예: 서울, 수서, 부산) |
| `--seat` | `general` | `general`=일반석, `special`=특실 |
| `--adults` | `1` | 성인 인원 |
| `--year` | 자동 | 미지정 시 가장 가까운 미래 연도로 설정 |
| `--interval` | `8.0` | 폴링 간격(초), ±30% 지터 적용 (권장 6~15초) |
| `--train-type` | `KTX` | 열차 종류 (코레일 전용). `KTX`, `KTX_SANCHEON`, `ITX_SAEMAEUL`, `SAEMAEUL`, `MUGUNGHWA`, `ALL` |
| `--allow-later` | off | 지정 시각 **이후** 열차도 예약 시도 |
| `--window-min` | `0` | `--allow-later`와 함께, 최대 +N분 이내 열차만 (0=제한 없음) |

## 파일 구성

| 파일 | 역할 |
|------|------|
| `korail_macro.py` | 진입점. 인자 파싱, 폴링 루프, 예약·검증·알림 오케스트레이션 |
| `train_service.py` | 코레일/SRT 공통 추상화. 예외를 통합 모델로 번역 |
| `dynapath.py` | 코레일 DynaPath 토큰 생성·세션 몽키패치 (MACRO ERROR 우회) |
| `telegram_alert.py` | 텔레그램 봇 알림 전송 |
| `win_focus.py` | WSL에서 Windows 터미널 창 최대화·포그라운드 |

## 동작 방식

1. 로그인 (코레일은 DynaPath 패치 후 로그인)
2. `--interval` 간격(±30% 지터)으로 열차 검색
3. 출발 시각이 일치하는(또는 `--allow-later` 범위 내) 열차 중 요청한 좌석 등급이 잡히는 후보를 예약 시도
4. 예약 성공 시 서버 예약 목록과 대조해 검증 → 콘솔 배너 + 텔레그램 + 터미널 팝업
5. 검증 실패(위장 응답 의심) 시 사용자 확인을 위해 매크로 종료

## ⚠️ 주의

- 본 도구는 **개인적인 학습·편의 목적**으로 작성된 것입니다.
- 코레일/SRT의 이용약관상 자동화 도구 사용은 제한될 수 있으며, 과도한 요청은 **계정 차단**으로 이어질 수 있습니다. 폴링 간격을 너무 짧게 두지 마세요.
- 사용에 따른 모든 책임은 사용자 본인에게 있습니다.
