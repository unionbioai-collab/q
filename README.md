# 인쇄물 QR 관리

브로셔·전시 패널에 인쇄한 QR이 어떤 페이지를 열지 관리합니다.
QR 이미지는 한 번 발급하면 바뀌지 않고, 연결할 웹페이지나 PDF(목적지)는 인쇄 후에도 언제든 바꿀 수 있습니다.

### **[관리 페이지 →](https://unionbioai-collab.github.io/q/admin/)**

담당자 아이디·비밀번호로 로그인해 QR 발급, 목적지 변경, 파일 받기를 한 화면에서 합니다. 계정은 저장소 관리자가 만들어 줍니다.

GitHub 계정(저장소 쓰기 권한)으로 직접 하려면:

| 하고 싶은 일 | 여기를 누르세요 |
|---|---|
| 새 인쇄물에 넣을 QR 만들기 | [새 QR 발급 →](https://github.com/unionbioai-collab/q/actions/workflows/qr-create.yml) |
| 이미 인쇄한 QR이 열 페이지 바꾸기 | [목적지 변경 →](https://github.com/unionbioai-collab/q/actions/workflows/qr-update.yml) |
| 방금 실행한 작업 결과 보기 | [실행 결과 확인 →](https://github.com/unionbioai-collab/q/actions) |
| 사이트가 안 열릴 때 다시 배포 | [사이트 재배포 →](https://github.com/unionbioai-collab/q/actions/workflows/deploy.yml) |
| 처음 쓰는 분 · 자세한 방법 | [운영 안내](docs/운영안내.md) |

링크를 연 뒤 오른쪽의 **Run workflow** 버튼을 누르고 칸을 채워 실행합니다.

> [!WARNING]
> 공개 저장소입니다. 관리명·목적지 주소·변경 이력을 누구나 볼 수 있으니 내부 문서 주소나 비공개 정보는 넣지 마세요.

## QR 목록

아직 발급한 QR이 없습니다. 위의 **관리 페이지**에서 시작하세요.

관리명으로 찾을 때는 브라우저 찾기(Ctrl+F)를 쓰세요. **SVG**는 브로셔 편집용, **PNG**는 문서용입니다. 링크를 열고 마우스 오른쪽 버튼 → 다른 이름으로 저장.



<!-- 이 파일은 data/links/의 데이터로 자동 생성됩니다. 직접 고치지 마세요. -->
