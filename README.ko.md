<div align="center">

# GuDuu: 내가 관리하는 서버에서 실행되는 나만의 개인 AI

**[🌐 공식 웹사이트](https://www.guduu.co) · [📖 설치 안내](docs/selfhost/guide.ko.md) · [빠른 시작](#빠른-시작) · [예정된 기능](#예정된-기능) · [로드맵](#로드맵) · [문의하기](CONTACT.md#한국어)**

[English](README.md) · [繁體中文](README.zh-TW.md) · [日本語](README.ja.md) · 한국어

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png">
  <img alt="GuDuu, 내 서버에서 실행되는 개인 AI" src="docs/assets/banner-light.png" width="760">
</picture>

![상태: 공개 베타](https://img.shields.io/badge/%EC%83%81%ED%83%9C-%EA%B3%B5%EA%B0%9C%20%EB%B2%A0%ED%83%80-7EDC9A?labelColor=2B2F36)
[![TestFlight: 1.96.67 (147)](https://img.shields.io/badge/TestFlight-1.96.67%20%28147%29-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](https://testflight.apple.com/join/1FxhUgFM)
[![macOS: 오픈 소스](https://img.shields.io/badge/macOS-%EC%98%A4%ED%94%88%20%EC%86%8C%EC%8A%A4-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](#로드맵)
[![iOS: 오픈 소스](https://img.shields.io/badge/iOS-%EC%98%A4%ED%94%88%20%EC%86%8C%EC%8A%A4-7EDC9A?labelColor=2B2F36&logo=apple&logoColor=white)](#로드맵)
[![Windows: 2027년 1월](https://img.shields.io/badge/Windows-2027%EB%85%84%201%EC%9B%94-C9CED6?labelColor=2B2F36&logo=data%3Aimage%2Fsvg%2Bxml%3Bbase64%2CPHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0iI2ZmZiI%2BPHBhdGggZD0iTTIgMmg5LjV2OS41SDJ6TTEyLjUwMCAySDIydjkuNTAwaC05LjUwMHpNMiAxMi41MDBoOS41MDBWMjJIMnpNMTIuNTAwIDEyLjUwMEgyMlYyMmgtOS41MDB6Ii8%2BPC9zdmc%2B&logoColor=white)](#로드맵)
[![Android: 2027년 1월](https://img.shields.io/badge/Android-2027%EB%85%84%201%EC%9B%94-C9CED6?labelColor=2B2F36&logo=android&logoColor=white)](#로드맵)

[![라이선스: AGPL-3.0](https://img.shields.io/badge/%EB%9D%BC%EC%9D%B4%EC%84%A0%EC%8A%A4-AGPL--3.0-8EC5FF?labelColor=2B2F36&logo=gnu&logoColor=white)](LICENSE)
![개발 언어: Python, Swift](https://img.shields.io/badge/%EA%B0%9C%EB%B0%9C%20%EC%96%B8%EC%96%B4-Python%20%C2%B7%20Swift-8EC5FF?labelColor=2B2F36&logo=python&logoColor=white)
[![채팅: Matrix](https://img.shields.io/badge/%EC%B1%84%ED%8C%85-Matrix-8EC5FF?labelColor=2B2F36&logo=matrix&logoColor=white)](https://matrix.org)

<a href="https://wa.me/16463257453"><img src="docs/assets/social/whatsapp.ko.svg" alt="소셜 미디어: WhatsApp"></a><a href="https://x.com/GuDuuOS"><img src="docs/assets/social/x-guduuos.svg" alt="X: @GuDuuOS"></a><a href="https://x.com/AnzzoGD"><img src="docs/assets/social/x-anzzogd.svg" alt="X: @AnzzoGD"></a>

<table>
<tr><td><a href="#주요-기능"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/main-ai.ko.dark.svg"><img alt="메인 AI: 목표를 단계로 나눠 확인 (사용 가능)" src="docs/assets/features/main-ai.ko.light.svg"></picture></a></td><td><a href="#주요-기능"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/memory.ko.dark.svg"><img alt="기억: 언제든 수정하고 삭제 (사용 가능)" src="docs/assets/features/memory.ko.light.svg"></picture></a></td></tr>
<tr><td><a href="#주요-기능"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/own-server.ko.dark.svg"><img alt="내 서버: 앱을 내 서버에 연결 (사용 가능)" src="docs/assets/features/own-server.ko.light.svg"></picture></a></td><td><a href="#예정된-기능"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/features/sovereign-ai.ko.dark.svg"><img alt="소버린 AI: 개인정보는 내 컴퓨터에 (출시 예정)" src="docs/assets/features/sovereign-ai.ko.light.svg"></picture></a></td></tr>
</table>

</div>

GuDuu는 이루고 싶은 일을 함께 챙기는 개인 AI입니다. 대화를 나누고,
목표를 단계로 나눈 뒤 결과가 나올 때까지 이어서 확인합니다. 중요한 내용을 기억하며, 언제든지 수정하거나 삭제할 수 있습니다. 채팅은 개방형
[Matrix](https://matrix.org) 프로토콜로 작동하므로 사람과 AI가 같은 대화에 참여할 수 있습니다.

이 저장소는 오픈 소스 **개인용 에디션**입니다. 직접 실행할 수 있는 서버와
Mac, iPhone, iPad 앱이 들어 있습니다. Windows와 Android 앱은 2027년 1월 중순에 공개할 예정입니다.

> **공개 베타.** [단계별 안내](docs/selfhost/guide.ko.md)를 따라 내 서버에서 GuDuu를 사용해 볼 수
> 있습니다. 설치하려면 명령줄 사용 경험이 필요하고, 기능은 바뀔 수 있으니 백업해 두세요. [현재 상태](#현재-상태)를 확인하세요.

## 앱 사용해 보기

앱은 아직 App Store에 출시되지 않았습니다. iOS 17 이상의 iPhone 또는 iPad에서 테스트에 참여할 수 있습니다.

**[TestFlight로 테스트 참여하기](https://testflight.apple.com/join/1FxhUgFM)** · 현재 테스트 버전: **1.96.67 (147)**

1. App Store에서 Apple의 무료 TestFlight 앱을 설치한 다음 위 링크를 엽니다.
2. 설치하기 전에 TestFlight에 표시된 GuDuu 버전이 **1.96.67 (147)** 인지 확인하세요.
   "이전 빌드"에서 옛 버전을 선택하지 마세요.
3. 옛 버전이 이미 설치되어 있다면 TestFlight에서 "업데이트"를 누르세요.

참여 인원은 제한되며 각 버전은 90일 후 만료됩니다. 이 앱은 GuDuu 공식 앱입니다. 로그인 화면에서 내 서버를 선택하지 않으면
공식 서비스를 사용하며, 이 저장소에 없는 일부 내용이 포함됩니다. Mac에서는 [소스에서 빌드](apple/README.md)하세요.

## 주요 기능

- **메인 AI**: 목표, 파일, 기록을 이해하는 비서입니다. 대신 작업하기 전에 먼저 확인을 받습니다.
- **목표**: 목표를 단계로 나누고, 실제 결과를 기준으로 완료 처리하며, 끝나지 않은 목표를 정기적으로 점검합니다.
- **직접 관리하는 기억**: AI가 아는 내용을 보고, 확인하고, 수정하고, 잊게 할 수 있습니다.
- **메시지**: Matrix 기반 개인 채팅과 채널에 사람과 AI가 함께 참여합니다.
- **파일과 조사**: 문서를 만들고, 공개 웹페이지를 출처와 함께 조사합니다.
- **앱 연결**: Google Workspace, Notion, Slack, GitHub, Dropbox, MCP 서버용 코드를 포함합니다.
  직접 호스팅하는 서버에서는 Google, Notion, Slack, Dropbox, X 및 OAuth를 사용하는 MCP 서버의
  브라우저 로그인을 아직 지원하지 않습니다.

<p align="center">
  <img alt="메인 AI가 달리기 목표를 단계별 계획으로 나눈 화면" src="docs/assets/app-goal-plan.png" width="270">
  &nbsp;&nbsp;
  <img alt="메인 AI가 이메일 초안을 쓰고 보내기 전에 확인을 기다리는 화면" src="docs/assets/app-email-draft.png" width="270">
</p>

*베타 버전 iPhone 앱이며 대화 내용은 가상입니다.*

## 예정된 기능

### 소버린 AI: 개인정보 보호를 중심으로

가장 중요하게 생각하는 방향입니다. 소버린 AI(Sovereign AI)는 사적인 정보를 내가 소유한 기기에
둘 수 있도록 하는 계획입니다.

- **내 컴퓨터에서 실행되는 모델**: 일상적인 요청을 로컬에서 처리합니다. Mac부터 시작합니다.
- **기억은 내 곁에**: 개인 기억과 지식을 암호화해 내 기기에 저장합니다.
- **개인정보를 먼저 숨김**: 더 큰 클라우드 모델이 필요할 때는 이름, 번호 등 민감한 내용을 바꾼 뒤 내보냅니다.
- **공유할 내용은 직접 결정**: 무엇을, 누구에게, 왜 보내는지 확인한 다음 허용하거나 거부합니다.

첫 버전은 2027년 1월에 출시할 예정입니다. 현재 개발 중이며 이번 공개에는 포함되지 않습니다.

### 앱 오픈 소스 공개

- **Mac, iPhone, iPad**: 공개되었습니다. [`apple/`](apple/README.md)를 참고하세요.
- **Windows와 Android**: 2027년 1월 중순 예정입니다.

### 그 밖의 계획

- 직접 호스팅하는 서버에서 Google, Notion, Slack 등에 로그인하기
- Mac과 Linux용 명령어 한 줄 설치(2027년 1월 예정)

이는 계획이며 일정은 바뀔 수 있습니다. 순서는 [로드맵](#로드맵)을 참고하세요.

## 현재 상태

| 항목 | 상태 |
| --- | --- |
| 로컬 서버에서 로그인 및 Matrix 메시지 | 개발용으로 사용 가능 |
| 내 모델 키를 쓰는 직접 호스팅용 개인 AI API | 사용 가능. 관리자가 앱의 '서버 설정'에서 설정합니다(설정 페이지도 사용 가능) |
| 소스에서 빌드하는 Mac, iPhone, iPad 앱 | 소스 코드 공개 |
| 앱을 내 서버에 연결 | 사용 가능, 로그인 화면에서 선택 |
| [내 서버용 설치 프로그램](server/distro/private-node/README.md) | 공개 베타. Docker, Python 3.11 이상, 로그인 코드를 보낼 이메일 계정 필요 |
| 명령어 한 줄 설치 | 아직 지원하지 않음, 2027년 1월 예정 |

## 빠른 시작

Docker(Compose 포함), Python 3.12, Git이 필요합니다. 모든 서비스는 `127.0.0.1`에서만 열립니다.

```bash
git clone https://github.com/GuDuu-24601/GuDuu.git
cd GuDuu/server
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-dev.lock.txt
.venv/bin/python distro/dev/bootstrap.py
docker compose -f distro/dev/docker-compose.yml up -d --build
.venv/bin/python distro/dev/e2e_login.py
```

마지막 명령은 테스트 사용자로 로그인하고, 방을 만들고, 메시지를 보내 정상 작동을 확인합니다.
여기서는 로그인과 메시지 기능만 시작됩니다. AI 서비스를 추가하려면
[개인 API 안내](server/distro/personal-api/README.md)(영어)를 참고하세요.

중지하려면 `docker compose -f distro/dev/docker-compose.yml down`을 실행하세요.
이 개발 환경은 로그인 코드를 로컬 파일에 기록하므로 인터넷에 공개하지 마세요.

## 로드맵

1. 서버 소스 코드와 로컬 개발 환경(이번 공개)
2. Mac, iPhone, iPad 앱 소스 코드(이번 공개)
3. Windows 및 Android 소스 코드(2027년 1월 중순 예정)
4. 소버린 AI: 내 컴퓨터에서 실행되는 개인정보 보호 중심 AI(첫 버전 2027년 1월 예정)
5. Mac과 Linux용 명령어 한 줄 설치 프로그램(2027년 1월 예정)

## 오픈 소스와 공식 서비스

개인용 에디션은 자유 소프트웨어입니다. AGPL 조건에 따라 사용, 수정, 호스팅, 판매할 수 있습니다.
모델 사용량을 포함하는 GuDuu 공식 서비스는 별도의 유료 구독입니다.
이 소스 코드에는 서비스 인증 정보나 모델 크레딧이 포함되어 있지 않습니다.

## 기업용 에디션

이 저장소는 개인용 에디션입니다. 회사나 조직에서 기업용 에디션이 필요하면 [문의해 주세요](CONTACT.md#한국어).

## 참여 및 라이선스

[기여 안내](CONTRIBUTING.md)와 [행동 강령](CODE_OF_CONDUCT.md)을 읽어 주세요.
보안 문제는 [SECURITY.md](SECURITY.md)에 설명된 방법으로 비공개로 알려 주세요.

Copyright © 2026 GUDUUOS INC. GuDuu 자체 코드는 [AGPL-3.0-only](LICENSE) 라이선스를 따릅니다.
타사 구성 요소에는 각각의 라이선스가 적용됩니다([THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
GuDuu 이름과 로고는 라이선스 대상이 아닙니다([TRADEMARKS.md](TRADEMARKS.md)).

이 번역과 [영어 버전](README.md)의 내용이 다르면 영어 버전이 우선합니다.
