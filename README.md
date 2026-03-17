# AWS RI/SP Purchase Planner

AWS Cost and Usage Report (CUR) 데이터를 기반으로 Reserved Instances 및 Savings Plans 구매 계획을 AI로 분석하고 추천하는 Streamlit 웹 애플리케이션입니다.

## 주요 기능

- **CUR 데이터 분석**: Parquet, CSV, CSV.GZ 파일 업로드 (다중 파일 지원, 최대 2GB)
- **서비스별 Coverage 분석**: EffectiveCost 기반 RI/SP Coverage 계산 (All Upfront 포함 공정 비교)
- **ARN별 Utilization 분석**: CUR 네이티브 필드(UnusedRecurringFee, UnusedAmortizedUpfrontFee) 활용
- **Usage Statistics**: stability_score, daily p10/p50/p90 기반 RI vs SP 판단
- **AI 기반 구매 계획 추천**: Amazon Bedrock를 통한 3가지 플랜 (Balanced, Cost-Optimized, Flexibility)
- **AI 어드바이저 채팅**: 계획에 대한 질문, CUR 데이터 분석, 조건 변경 요청
- **구매 CLI 생성**: 추천 항목 선택 후 AWS CLI 명령어 자동 생성
- **만료 타임라인**: 향후 6개월 이내 만료 예정 RI/SP 추적
- **AWS Pricing API 연동**: 실시간 할인율 조회 (fallback 정적 테이블 포함)

## 사전 요구사항

- Python 3.10+
- AWS 자격 증명 (Bedrock, Pricing API, Cost Explorer 접근용)
- CUR 데이터 파일 (Parquet 또는 CSV 형식)

## 설치

```bash
python -m venv venv
source venv/bin/activate
pip install -e ".[dev]"
```

## 실행

### Streamlit 웹 UI (권장)

```bash
streamlit run app.py
```

### CLI

```bash
python main.py --file data/cur_report.parquet --strategy mixed --target-coverage 80
```

## 사용 방법

1. 사이드바에서 CUR 파일 업로드 (Parquet/CSV)
2. 구매 전략, 목표 Coverage, 약정 기간, 결제 옵션, 리전 설정
3. AI 모델 선택 후 "계획 생성" 클릭
4. 4개 탭에서 결과 확인:
   - **Overview**: 전체 Coverage, 서비스별 비용, 게이지 차트
   - **Coverage 분석**: 서비스별 상세 Coverage, ARN별 Utilization
   - **구매 계획**: 3가지 플랜별 구매 항목, 예상 Coverage, CLI 생성
   - **만료 타임라인**: 향후 6개월 만료 예정 RI/SP

## AWS 자격 증명

```bash
aws configure
# 또는
export AWS_ACCESS_KEY_ID=...
export AWS_SECRET_ACCESS_KEY=...
export AWS_DEFAULT_REGION=us-east-1
```

필요한 IAM 권한:
- `bedrock:InvokeModel` (AI 어드바이저)
- `pricing:GetProducts` (할인율 조회)
- `ce:GetReservationCoverage` (보조 데이터)
- `ec2:DescribeReservedInstancesOfferings` (Size Flexibility 확인)

## 지원 서비스

| 서비스 | RI | Savings Plans |
|--------|-----|---------------|
| EC2 | Standard, Convertible | Compute SP, EC2 Instance SP |
| RDS | Standard | Database SP |
| ElastiCache | Standard | Database SP |
| OpenSearch | Standard | - |
| Redshift | Standard, Serverless Reservation | - |
| SageMaker | - | SageMaker SP |
| Lambda | - | Compute SP |
| Fargate (ECS/EKS) | - | Compute SP |
| DynamoDB | Standard | Database SP |
| MemoryDB | Standard | - |

## 프로젝트 구조

```
├── app.py                          # Streamlit 웹 UI
├── main.py                         # CLI 진입점
├── pyproject.toml                  # 의존성 및 프로젝트 설정
├── .streamlit/config.toml          # Streamlit 설정 (업로드 2GB)
├── src/ri_sp_planner/
│   ├── models.py                   # 데이터 모델 (RI/SP 타입, Coverage, PurchaseItem 등)
│   ├── parser.py                   # CUR 파서 (CUR 2.0 + Legacy 포맷)
│   ├── ingestion.py                # 데이터 수집 (파일, S3, Athena)
│   ├── coverage.py                 # Coverage/Utilization/Usage Statistics 분석
│   ├── expiration.py               # 만료 타임라인 추적
│   ├── pricing.py                  # AWS Pricing API 연동 + fallback 할인율
│   ├── recommender.py              # 구매 계획 생성 + 예상 Coverage 계산
│   ├── ai_advisor.py               # Bedrock AI 어드바이저 (프롬프트, 파싱, 채팅)
│   ├── agent.py                    # 에이전트 오케스트레이터
│   ├── report.py                   # 보고서 생성 (JSON, CSV, Excel)
│   └── notification.py             # 알림 관리
├── tests/                          # 단위 테스트 + Property-Based 테스트
└── data/                           # CUR 데이터 파일 (gitignore)
```

## 테스트

```bash
pytest                                    # 전체 테스트
pytest tests/test_coverage.py -v          # Coverage 테스트
pytest -k "not property" --tb=short       # PBT 제외 빠른 테스트
```

## 기술 스택

- **UI**: Streamlit, Plotly
- **AI**: Amazon Bedrock (Claude, Nova 등)
- **데이터**: pandas, numpy, pyarrow
- **AWS**: boto3 (Pricing API, Cost Explorer, Bedrock)
- **테스트**: pytest, Hypothesis (Property-Based Testing)

## 라이선스

MIT License
