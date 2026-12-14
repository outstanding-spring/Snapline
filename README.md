# Snapline

Windows용 간편 스크린샷 앱입니다. Python 3.10 이상이 필요합니다.

## 실행

`run_snapline.bat`을 실행하면 필요한 라이브러리를 설치하고 앱을 시작합니다. 또는 PowerShell에서 `python -m pip install -r requirements.txt` 후 `python .\snapline.py`를 실행하세요. 앱은 처음부터 알림 영역(시스템 트레이)에서 실행됩니다. 트레이 메뉴의 `Snapline 열기`를 선택해 창을 표시하세요.

## 설치 파일

Windows x64 설치 파일은 GitHub 저장소의 **Releases**에서 받을 수 있습니다. 무서명 빌드는 처음 실행할 때 Windows SmartScreen 경고가 표시될 수 있습니다.

설치 파일을 직접 만들려면 Inno Setup을 설치한 뒤 `build_installer.ps1`을 실행하세요. 예: `powershell -ExecutionPolicy Bypass -File .\build_installer.ps1 1.0.1`. GitHub Actions 배포는 `v1.0.1` 형식의 태그를 푸시하면 빌드와 Release 생성을 자동으로 수행합니다. 새 버전은 사용자가 Releases에서 내려받아 설치해야 합니다. 설치는 기존 버전을 갱신하고 사용자 설정은 `%APPDATA%\Snapline`에 남습니다.

## 저장소 이용 안내

Snapline은 MIT 라이선스로 공개하는 오픈소스 소프트웨어입니다. 저작권자는 Nyangin이며, 자세한 이용 조건은 `LICENSE`를 확인하세요.

## 기능

- 영역 지정: 드래그 선택과 빨간 3분할 가이드선
- 창 캡처, 전체 화면, 지정 크기 캡처
- 스크롤 캡처: 페이지 내용을 클릭하면 끝까지 자동 스크롤하고 화면을 연결 (Esc로 중단)
- 캡처 목록, 저장 경로, 자동 저장/복사, Windows 시작 프로그램 설정
- 기본 영역 캡처 단축키 `Ctrl + Shift + S`
- 최소화, 닫기, 메인 창에서 Esc를 누르면 트레이로 숨김
- 트레이 메뉴에서 창 다시 열기, 영역 캡처, 완전히 종료

스크롤 캡처는 페이지의 스크롤할 영역을 한 번 클릭해 시작합니다. 영역 선택과 창 선택은 Windows 가상 화면 전체를 사용하므로 보조 모니터에서도 동작합니다. 창 선택은 마우스 아래의 앞쪽 창을 기준으로 하며, 캡처에는 창 테두리가 포함될 수 있습니다.
