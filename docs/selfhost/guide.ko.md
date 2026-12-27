# 나만의 GuDuu 서버 운영하기

이 가이드는 빈 서버에서 시작해 GuDuu 앱에서 내 서버의 메인 AI와 대화하기까지의 과정을
안내합니다. 처음 빌드를 포함해 약 30분이 걸립니다.

[English](guide.en.md) · [繁體中文](guide.zh-TW.md) · [日本語](guide.ja.md) ·
참고 문서: [server/distro/private-node/README.md](../../server/distro/private-node/README.md)

> GuDuu는 **공개 베타(Public Beta)** 입니다. 1.0 전까지 변경될 수 있습니다. 기존 서버에
> 업데이트를 설치하는 방법은 아직 제공되지 않습니다.

## 준비물

| | |
|---|---|
| **서버** | CPU 2코어, 메모리 8 GiB(Docker에 최소 4 GiB), 여유 디스크 15 GiB. 이 가이드는 Ubuntu 24.04 클라우드 서버를 사용합니다. 집 컴퓨터도 가능합니다(참고 문서 참조). |
| **도메인** | `chat.example.com`처럼 DNS 레코드를 바꿀 수 있는 이름. 서버의 영구적인 이름이 됩니다. |
| **메일 계정** | 로그인 코드를 보낼 SMTP 설정. 없으면 아무도 로그인할 수 없습니다. |
| **모델 API** | OpenAI 호환 API의 주소, 모델 이름, 키(OpenAI, Google Gemini 또는 내 컴퓨터의 Ollama). |
| **GuDuu 앱** | Mac, iPhone 또는 iPad. |

내 서버의 계정은 GuDuu 공식 서비스와 별개이며 GuDuu 크레딧도 사용하지 않습니다. 메인 AI는
선택한 모델 API를 사용하고, 요금은 해당 제공자가 청구합니다.

## 1. 도메인을 서버로 연결하기

1. DNS 서비스에서 도메인의 **A 레코드**에 서버의 공인 IPv4 주소를 추가합니다(IPv6는 **AAAA 레코드**).
2. 서버 방화벽에서 **TCP 80번과 443번 포트**를 엽니다. 80번은 HTTPS 인증서를 받을 때만 사용합니다.

도메인은 모든 계정 이름의 일부가 되며(예: `@anna:chat.example.com`) **나중에 바꿀 수 없습니다**.

## 2. Docker, Git, Python 설치하기

SSH로 서버에 로그인한 뒤 다음을 실행합니다.

```sh
sudo apt update
sudo apt install -y git python3-venv
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
```

`sudo` 없이 `docker`를 쓸 수 있도록 로그아웃했다가 다시 로그인한 뒤 확인합니다.

```sh
docker compose version
python3 --version
```

compose 플러그인이 포함된 Docker와 Python 3.11 이상이 필요합니다. 다른 운영체제에서는
[Docker 설치 가이드](https://docs.docker.com/engine/install/)를 따르세요.

## 3. GuDuu 받기

```sh
git clone https://github.com/GuDuu-24601/GuDuu.git
cd GuDuu/server
python3 -m venv ~/guduu-installer
. ~/guduu-installer/bin/activate
pip install --require-hashes -r distro/private-node/requirements.lock.txt
```

이후 단계는 `GuDuu/server` 폴더에서 이 환경을 켠 상태로 실행합니다(다시 로그인했다면
`. ~/guduu-installer/bin/activate`).

## 4. 메일 설정 작성하기

나만 읽을 수 있는 파일을 만듭니다. 예: `~/smtp.json`

```sh
nano ~/smtp.json
chmod 600 ~/smtp.json
```

```json
{"host": "smtp.example.com", "port": 465, "security": "ssl",
 "username": "noreply@example.com", "password": "SMTP 비밀번호",
 "sender": "noreply@example.com", "sender_name": "GuDuu"}
```

- `host`와 `port`는 메일 서비스의 SMTP 설정을 그대로 옮깁니다. `security`는 `ssl`(보통 465번)
  또는 `starttls`(보통 587번)입니다.
- 많은 서비스가 계정 비밀번호 대신 앱 비밀번호나 SMTP 전용 비밀번호를 요구합니다. Gmail은 2단계
  인증을 켜야 앱 비밀번호를 만들 수 있고, 일부 Google Workspace 계정은 만들 수 없습니다. 그럴 때는
  다른 메일 서비스를 사용하세요.
- `sender`는 그 계정으로 보낼 수 있는 주소여야 합니다.

## 5. 설치하고 시작하기

도메인을 내 것으로 바꿉니다.

```sh
python3 distro/private-node/setup.py --directory ~/guduu-node \
  --domain chat.example.com --smtp-config ~/smtp.json --start
```

처음 실행할 때 서비스를 빌드하므로 5~15분이 걸립니다. 마지막에 다음과 같이 표시됩니다.

```text
In the GuDuu App sign-in screen tap the server button, choose "Your own server" and enter: chat.example.com

Set up this server in the GuDuu App: sign in, then enter this setup code (single use, valid for 30 minutes):
    K7QDM-9P2FX
The account that enters it becomes this server's administrator.
```

설정 코드를 적어 두세요. 8단계에서 앱에 입력합니다. 설치 폴더(`~/guduu-node`)에는 서버의 키가
있으므로 데이터베이스와 함께 백업하세요.

## 6. 서버 점검하기

```sh
python3 distro/private-node/doctor.py --directory ~/guduu-node --online --runtime
```

모든 항목이 `pass`여야 합니다. 실패한 항목에는 해결 방법(`remedy`)이 표시됩니다.

## 7. 앱에서 로그인하기

1. GuDuu 앱을 열고 로그인 화면 왼쪽 위의 서버 버튼(**GuDuu 공식**)을 탭합니다.
2. **내 서버** 를 탭하면 아래에 **서버 주소** 칸이 나타납니다. 도메인을 입력하고 **연결** 을 탭합니다.

   ![서버 선택](images/ko/01-choose-server.png)

   방금 설정한 도메인에 연결되지 않으면 1분 기다렸다가 **연결** 을 다시 탭합니다.
3. 앱이 서버를 보여 주고 인증서를 확인합니다. **이 서버 사용** 을 탭합니다.

   ![서버를 찾음](images/ko/02-server-found.png)

4. **이메일 / GuDuu 번호** 에 이메일을 입력하고 계속합니다. 4단계에서 설정한 메일 계정에서 6자리
   코드가 옵니다(스팸함도 확인하세요). 코드를 입력하고 **인증 후 계속** 을 탭합니다. 새 계정은 여기서
   표시 이름을 정하거나 **건너뛰기** 를 탭합니다. 이어서 **동의하고 로그인** 을 탭합니다.

   ![로그인 코드](images/ko/03-email-code.png)

## 8. 관리자 되기

처음 로그인하면 앱이 바로 **서버 설정** 을 열고 5단계의 **설정 코드** 를 묻습니다. Mac에서는 같은 창의
**설정** 안에 있는 한 페이지로, iPhone과 iPad에서는 채팅 위에 열립니다. 입력하고 **확인** 을 탭하면 내
계정이 이 서버의 관리자가 됩니다. 다른 계정에는 이 설정이 보이지 않습니다. **나중에** 를 탭했다면
**설정** 에서 다시 열 수 있습니다.

![설정 코드](images/ko/04-setup-code.png)

코드가 만료(30분)되었거나 잃어버렸다면 서버에서 새 코드를 출력합니다.

```sh
docker compose -f ~/guduu-node/compose.json exec -T personal-api python -c 'import app; app.setup_code()'
```

## 9. 모델 고르기

**모델 제공자** 에서 하나를 고릅니다.

- **OpenAI**: **모델**(예: `gpt-4o-mini`)과 **API 키** 를 입력합니다.
- **기타**: 모든 OpenAI 호환 API. **API 주소**, **모델**, **API 키** 를 입력합니다. Google Gemini의
  주소는 `https://generativelanguage.googleapis.com/v1beta/openai`이고, 작은 모델은
  `gemini-3.1-flash-lite`입니다.
- **Ollama**: 내 컴퓨터의 모델. GPU나 빠른 컴퓨터가 필요합니다. 자세한 내용은 참고 문서를 보세요.

**저장** 을 탭합니다. 키는 내 서버에 저장되며 다시 표시되지 않습니다. 나중에 같은 키를 계속 쓰려면
칸을 비워 두세요.

![모델 제공자](images/ko/05-model-provider.png)

**다른 서버와 채팅** 은 기본값이 **꺼짐** 이라 내 서버의 계정끼리만 채팅할 수 있습니다. 나중에
여기서 바꿀 수 있습니다.

## 10. 메인 AI와 대화하기

**완료** 를 탭합니다. 짧은 둘러보기가 끝나면 메인 AI에게 메시지를 보내 보세요. 처음에는 메인 AI가 데이터를
어떻게 쓰는지 안내가 나옵니다. 메시지는 선택한 모델로 보내지고 그 제공업체의 규칙에 따라 처리됩니다.
**동의 후 계속** 을 탭하면 메인 AI가 그 모델로 답합니다.

![메인 AI 답변](images/ko/06-main-ai.png)

## 이후

- 관리자의 앱 **설정** 에는 **서버 설정** 이 계속 있습니다. Mac에서는 왼쪽 아래 이름 옆의 톱니바퀴를
  누른 뒤 **서버 설정** 을 누릅니다. 모두 정상인지 보여 주며, 모델이나 다른 서버와의 채팅 설정을 바꿀
  수 있습니다.

  ![서버 설정](images/ko/07-server-settings.png)

- **새 멤버** 는 앱을 열어 내 서버를 고르고 이메일로 로그인합니다. 계정마다 GuDuu 번호가 부여됩니다.
- **메일 설정** 은 `~/guduu-node/secrets/smtp.json`에 있습니다. 수정한 뒤
  `docker compose -f ~/guduu-node/compose.json restart identity`를 실행합니다.
- **백업**: 설치 폴더(`secrets/`와 서명 키 포함)와 데이터베이스. 서명 키가 없으면 다른 서버가 내
  서버를 더 이상 알아보지 못합니다.
- **다시 설치**: 같은 설치 폴더를 그대로 쓰세요. 새 폴더에는 새 키가 만들어지고, 같은 도메인으로는
  GuDuu가 번호를 주지 않습니다.

## 문제 해결

| 증상 | 해결 방법 |
|---|---|
| 앱이 주소에 연결할 수 없다고 표시함 | DNS를 바꾼 뒤 1분 기다렸다가 다시 시도합니다. 80번과 443번 포트를 확인하고 6단계를 실행합니다. |
| 로그인 코드가 오지 않음 | 스팸함을 확인합니다. `smtp.json`(host, port, security, 앱 비밀번호)을 확인하고 `identity`를 다시 시작합니다. |
| 서버를 다시 설치한 직후 로그인할 때 "인증 응답을 확인할 수 없습니다"가 표시됨 | 한 번 더 시도합니다. 앱이 다시 설치된 서버에 새로 등록합니다. |
| 직접 빌드한 앱에 "Secure storage is unavailable"가 표시됨 | 개발 팀으로 서명하세요. 서명하지 않은 빌드는 키체인을 쓸 수 없습니다. |
| 설정 코드가 거부됨 | 한 번만 쓸 수 있고 30분 동안 유효합니다. 새 코드를 출력합니다(8단계). |
| 6단계에서 `numbers`가 `KEY_CHANGED`로 표시됨 | 이 도메인은 전에 다른 키로 설치되었습니다. 이전 설치 폴더를 쓰거나 새 도메인을 쓰세요. |
| 메인 AI가 답하지 않음 | **서버 설정** 에서 주소, 모델, 키를 확인합니다. 제공자가 그 키를 받아들여야 합니다. |
