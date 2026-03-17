# RI/SP Purchase Planner - Workflow Documentation

## 전체 워크플로우 개요

이 문서는 AWS Reserved Instances & Savings Plans Purchase Planner의 전체 워크플로우를 설명합니다.

## 6단계 파이프라인

### Step 1: 데이터 수집 (Data Collection)

**컴포넌트**: `DataIngestionEngine`, `CURParser`

**입력**:
- CUR 파일 경로 (CSV 또는 Parquet)
- S3 URI (s3://bucket/path/to/cur.csv)
- Athena 테이블 (database.table)

**처리**:
1. 데이터 소스 유형 확인
2. 데이터 로드 (파일/S3/Athena)
3. 필수 컬럼 검증
4. 정규화된 데이터 구조로 변환

**출력**: `NormalizedCURData`

**오류 처리**:
- 파일 없음 → 명확한 오류 메시지
- 잘못된 형식 → 지원 형식 안내
- S3 접근 불가 → IAM 정책 안내
- Athena 쿼리 실패 → CUDOS 설정 확인 안내
- 필수 컬럼 누락 → 누락 컬럼 목록 및 설정 가이드

### Step 2: 보조 데이터 수집 (Supplementary Data Fetch)

**컴포넌트**: `DataIngestionEngine`

**처리**:
1. AWS Cost Explorer API 호출 (기존 RI/SP 정보)
2. AWS Pricing API 호출 (가격 정보)
3. API 실패 시 fallback 처리

**출력**: `SupplementaryData`

**오류 처리**:
- API 호출 실패 → CUR 단독 분석으로 전환
- 제한 사항 목록 생성 및 사용자 안내

### Step 3: Coverage 및 Utilization 분석

**컴포넌트**: `CoverageAnalyzer`

**처리**:
1. 서비스별 Coverage 계산
   - RI Coverage = (RI 커버 비용 / 전체 비용) × 100
   - SP Coverage = (SP 커버 비용 / 전체 비용) × 100
   - Total Coverage = ((RI + SP) / 전체 비용) × 100
2. 인스턴스 패밀리별 세부 분류
3. 기존 커밋먼트의 Utilization 계산
   - RI Utilization = (실제 사용 / 구매 용량) × 100
   - SP Utilization = (실제 사용 금액 / 커밋 금액) × 100

**출력**: 
- `dict[str, ServiceCoverage]`
- `dict[str, ServiceUtilization]`

**경고**:
- 데이터 기간 30일 미만 → 정확도 제한 경고

### Step 4: 만료 추적 (Expiration Tracking)

**컴포넌트**: `ExpirationTracker`

**처리**:
1. 기존 커밋먼트의 만료일자 추출
2. 만료 타임라인 생성 (월별 그룹화)
3. 12개월 내 만료 예정 항목 식별
4. 만료로 인한 월별 Coverage 변동 예측

**출력**:
- `ExpirationTimeline`
- `dict[str, list[MonthlyCoverageProjection]]`

### Step 5: 구매 계획 생성 (Purchase Plan Generation)

**컴포넌트**: `PurchasePlanner`, `PlanRecommender`

**처리**:
1. 사용자 선호도 수집
   - 구매 전략 (RI 위주/SP 위주/혼합)
   - 목표 Coverage (기본값: 80%)
   - 약정 기간 (1년/3년/혼합)
   - 결제 옵션 (All/Partial/No Upfront/혼합)
   - 대상 리전
2. 최소 3가지 구매 계획 생성
   - **Flexibility Plan**: Convertible RI + Compute SP
   - **Cost-Optimized Plan**: Standard RI + EC2 Instance SP
   - **Balanced Plan**: 유연성과 비용의 균형
3. 각 계획의 Coverage 및 절감액 계산
4. 계획 비교 테이블 생성

**출력**: `list[PurchasePlan]`, `ComparisonTable`

**경고**:
- 목표 Coverage 95% 초과 → Waste 위험 경고

### Step 6: 보고서 생성 (Report Generation)

**컴포넌트**: `ReportGenerator`

**처리**:
1. 분석 결과를 지정된 형식으로 직렬화
   - JSON: 완전한 분석 결과
   - CSV: 구매 계획 항목 목록
   - Excel: 서식이 적용된 구매 계획
2. 파일 저장

**출력**: 파일 (analysis_result.json, purchase_plans.csv, purchase_plans.xlsx)

## 데이터 흐름

```
CUR Data Source
    ↓
[Data Ingestion Engine]
    ↓
Normalized CUR Data
    ↓
[AWS APIs] → Supplementary Data
    ↓
[Coverage Analyzer] → Coverage & Utilization
    ↓
[Expiration Tracker] → Timeline & Projections
    ↓
[Purchase Planner] → User Preferences
    ↓
[Plan Recommender] → 3+ Purchase Plans
    ↓
[Report Generator] → JSON/CSV/Excel Reports
```

## 오류 처리 전략

### 1. 데이터 수집 단계
- **실패 시**: 즉시 종료, 명확한 오류 메시지 제공
- **복구 불가**: 유효한 데이터 없이는 분석 불가

### 2. 보조 데이터 수집 단계
- **실패 시**: CUR 단독 분석으로 전환
- **복구 가능**: 제한 사항 안내 후 계속 진행

### 3. 분석 단계
- **데이터 부족**: 경고 메시지와 함께 제한적 분석 진행
- **서비스 없음**: 해당 서비스 분석 건너뛰기

### 4. 계획 생성 단계
- **높은 Coverage 목표**: 경고 메시지 표시 후 계속 진행
- **선호도 미지정**: 기본값 적용

## 사용자 안내 메시지

### 정보 메시지
- ✓ 성공 작업 표시
- 단계별 진행 상황 표시
- 분석 결과 요약

### 경고 메시지
- ⚠ 데이터 부족 (30일 미만)
- ⚠ AWS API 사용 불가
- ⚠ 높은 Coverage 목표 (95% 초과)

### 오류 메시지
- ✗ 파일 없음
- ✗ 접근 권한 부족
- ✗ 잘못된 형식
- ✗ 필수 컬럼 누락

## 확장 가능성

현재 구현은 핵심 워크플로우를 제공하며, 다음 기능을 추가할 수 있습니다:

1. **실제 구매 계획 생성**: 현재는 빈 플랜을 반환하지만, 실제 구매 항목 계산 로직 추가 가능
2. **알림 시스템 통합**: 이메일, Slack, SNS 등 실제 알림 전송
3. **대화형 CLI**: 사용자 선호도를 대화형으로 수집
4. **웹 인터페이스**: Flask/FastAPI 기반 웹 UI
5. **스케줄링**: 정기적 분석 및 보고서 생성
6. **비용 최적화 시뮬레이션**: What-if 분석 기능

## 테스트 전략

### 통합 테스트 (Integration Tests)
- 전체 워크플로우 end-to-end 테스트
- 다양한 데이터 소스 시나리오
- 오류 처리 시나리오

### 단위 테스트 (Unit Tests)
- 각 컴포넌트의 개별 기능 테스트
- 엣지 케이스 및 오류 조건

### 속성 기반 테스트 (Property-Based Tests)
- 무작위 입력에 대한 보편적 속성 검증
- 20개의 정확성 속성 검증

## 성능 고려사항

- **대용량 CUR 데이터**: Pandas를 사용하여 효율적 처리
- **API 호출 최소화**: 필요한 경우에만 호출, 실패 시 fallback
- **메모리 효율**: 스트리밍 처리 가능 (향후 개선)
- **병렬 처리**: 서비스별 분석 병렬화 가능 (향후 개선)
