"""Streamlit UI for RI/SP Purchase Planner."""

import streamlit as st
import plotly.graph_objects as go
import plotly.express as px
import pandas as pd
from decimal import Decimal
from datetime import date
import os

from ri_sp_planner.ingestion import DataIngestionEngine
from ri_sp_planner.coverage import CoverageAnalyzer
from ri_sp_planner.expiration import ExpirationTracker
from ri_sp_planner.recommender import PlanRecommender
from ri_sp_planner.ai_advisor import DEFAULT_MODEL_ID
from ri_sp_planner.models import (
    AnalysisResult,
    DataSourceType,
    PurchaseStrategy,
    CommitmentTerm,
    PaymentOption,
    UserPreferences,
    RI_SUPPORTED_SERVICES,
    SP_SUPPORTED_SERVICES,
)

st.set_page_config(
    page_title="RI/SP Purchase Planner",
    page_icon="💰",
    layout="wide",
)

# ── 스타일 ──────────────────────────────────────────────────────────────
st.markdown("""
<style>
.metric-card {
    background: #1e2130;
    border-radius: 8px;
    padding: 16px 20px;
    margin-bottom: 8px;
}
.plan-header {
    font-size: 1.1rem;
    font-weight: 600;
    margin-bottom: 4px;
}
.tag {
    display: inline-block;
    background: #2d3250;
    border-radius: 4px;
    padding: 2px 8px;
    font-size: 0.75rem;
    margin-right: 4px;
}
</style>
""", unsafe_allow_html=True)


# ── 세션 상태 초기화 ────────────────────────────────────────────────────
def init_state():
    defaults = {
        "cur_data": None,
        "supplementary": None,
        "coverage": None,
        "utilization": None,
        "timeline": None,
        "analysis": None,
        "plans": None,
        "data_loaded": False,
        "ai_available": False,
        "ai_model": "",
        "selected_model_id": "amazon.nova-pro-v1:0",
        # Chat 관련
        "chat_messages": [],          # [{role, content}]
        "plan_history": [],           # [{label, plans, timestamp}] - 모든 버전 기록
        "active_plan_version": 0,     # 현재 표시 중인 버전 인덱스
        "compare_version": None,      # 비교 대상 버전 인덱스
        "navigate_to_plans": False,   # 계획 생성 후 구매 계획 탭으로 이동 플래그
        "_pending_chat": False,        # chat 처리 대기 플래그
        "chat_open": False,            # AI chat 패널 open/close 상태
        "_compare_cache_key": None,    # 버전 비교 AI 분석 캐시 키
        "_compare_analysis": "",       # 버전 비교 AI 분석 결과
        "_bedrock_models": None,       # Bedrock 모델 목록 캐시 (None=미조회, []=조회실패)
        "_bedrock_models_loaded": False,  # 모델 목록 조회 완료 여부
        "loaded_files": [],            # 현재 세션에서 로드된 CUR 파일명 목록
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

init_state()


# ── 데이터 로드 (캐시) ──────────────────────────────────────────────────
@st.cache_data(show_spinner=False, ttl=300)
def fetch_bedrock_models() -> list[dict]:
    """
    현재 credential로 사용 가능한 Bedrock 텍스트 모델 목록을 조회한다.
    foundation models + inference profiles 모두 포함.
    결과는 5분간 캐시.
    """
    import boto3
    from botocore.exceptions import ClientError, NoCredentialsError

    models = []
    try:
        client = boto3.client("bedrock", region_name="us-east-1")

        # 1. Foundation Models (on-demand 지원 모델)
        resp = client.list_foundation_models(byOutputModality="TEXT")
        for m in resp.get("modelSummaries", []):
            status = m.get("modelLifecycle", {}).get("status", "")
            if status != "ACTIVE":
                continue
            modes = m.get("inferenceTypesSupported", [])
            if "ON_DEMAND" not in modes:
                continue
            model_id = m["modelId"]
            name = m.get("modelName", model_id)
            provider = m.get("providerName", "")
            models.append({
                "id": model_id,
                "label": f"{name} ({provider})",
                "source": "foundation",
            })

        # 2. Cross-region Inference Profiles (Claude 등 on-demand 미지원 모델용)
        try:
            prof_resp = client.list_inference_profiles(typeEquals="SYSTEM_DEFINED")
            for p in prof_resp.get("inferenceProfileSummaries", []):
                if p.get("status") != "ACTIVE":
                    continue
                profile_id = p.get("inferenceProfileId", "")
                name = p.get("inferenceProfileName", profile_id)
                models.append({
                    "id": profile_id,
                    "label": f"{name} [profile]",
                    "source": "profile",
                })
        except ClientError:
            pass  # inference profiles API 미지원 시 무시

    except (NoCredentialsError, ClientError) as e:
        return []

    return models
    engine = DataIngestionEngine()
    cur = engine.ingest_from_file(file_path, "parquet")
    try:
        supp = engine.fetch_supplementary_data(cur)
    except Exception:
        supp = None
    return cur, supp


@st.cache_data(show_spinner=False)
def load_cur_file(file_path: str):
    engine = DataIngestionEngine()
    fname = os.path.basename(file_path).lower()
    if fname.endswith(".parquet") or fname.endswith(".snappy.parquet"):
        fmt = "parquet"
    elif fname.endswith(".csv.gz") or fname.endswith(".gz"):
        fmt = "csv.gz"
    else:
        fmt = "csv"
    cur = engine.ingest_from_file(file_path, fmt)
    try:
        supp = engine.fetch_supplementary_data(cur)
    except Exception:
        supp = None
    return cur, supp


def run_analysis(cur_data, supplementary):
    analyzer = CoverageAnalyzer()
    tracker = ExpirationTracker()
    coverage = analyzer.calculate_coverage(cur_data, supplementary)
    utilization = analyzer.calculate_utilization(cur_data, supplementary)
    timeline = tracker.build_timeline(cur_data, supplementary)
    return coverage, utilization, timeline


def build_plans(coverage, utilization, timeline, prefs, model_id: str = "amazon.nova-pro-v1:0", cur_data=None):
    from ri_sp_planner.ai_advisor import BedrockAIAdvisor
    recommender = PlanRecommender()
    recommender._ai = BedrockAIAdvisor(model_id=model_id)

    # Usage Statistics 계산 (가이드 기반 stability_score, p10/p50/p90)
    usage_stats = []
    if cur_data:
        analyzer = CoverageAnalyzer()
        usage_stats = analyzer.compute_usage_statistics(cur_data, prefs.target_coverage_pct)

    analysis = AnalysisResult(
        coverage=coverage,
        utilization=utilization,
        timeline=timeline,
        coverage_projections={},
        plans=[],
        comparison=None,
        preferences=prefs,
        data_source=DataSourceType.FILE_UPLOAD,
        analysis_date=date.today(),
        supplementary_available=False,
    )
    # usage_statistics를 analysis에 캐시 (프롬프트 빌더에서 사용)
    analysis._usage_statistics = usage_stats

    # 3개 플랜을 병렬로 AI 호출 (각 플랜은 독립적)
    from concurrent.futures import ThreadPoolExecutor, as_completed
    with ThreadPoolExecutor(max_workers=3) as executor:
        future_bal = executor.submit(recommender.create_balanced_plan, analysis, prefs)
        future_cost = executor.submit(recommender.create_cost_optimized_plan, analysis, prefs)
        future_flex = executor.submit(recommender.create_flexibility_plan, analysis, prefs)

        bal = future_bal.result()
        cost = future_cost.result()
        flex = future_flex.result()

    analysis.plans = [bal, cost, flex]
    return analysis, recommender.ai_available, recommender.ai_model_id, recommender

# ── 사이드바: 데이터 소스 & 사용자 설정 ────────────────────────────────
with st.sidebar:
    st.title("⚙️ 설정")

    # AWS credential 상태 확인
    try:
        import boto3
        sts = boto3.client("sts")
        sts.get_caller_identity()
        _aws_cred_ok = True
    except Exception:
        _aws_cred_ok = False

    if not _aws_cred_ok:
        st.warning(
            "⚠️ AWS 자격 증명이 설정되지 않았습니다. "
            "AI 어드바이저 및 Pricing API 연동이 제한됩니다.\n\n"
            "`aws configure` 또는 환경변수 `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`를 설정해 주세요."
        )

    # --- 데이터 소스 ---
    st.subheader("📂 데이터 소스")
    data_dir = "data"
    os.makedirs(data_dir, exist_ok=True)

    # ── 파일 업로드 ──────────────────────────────────────────────────────
    uploaded = st.file_uploader(
        "CUR 파일 업로드 (parquet, csv.gz)",
        type=["parquet", "gz"],
        accept_multiple_files=True,
        help="업로드된 파일은 ./data 디렉토리에 저장됩니다",
        key=f"cur_file_uploader_{st.session_state.get('_upload_counter', 0)}",
    )

    if uploaded:
        already_saved = st.session_state.get("_uploaded_filenames", set())
        new_files = [uf for uf in uploaded if uf.name not in already_saved]

        if new_files:
            progress = st.progress(0, text="파일 저장 중...")
            saved = []
            for i, uf in enumerate(new_files):
                dest = os.path.join(data_dir, uf.name)
                with open(dest, "wb") as f:
                    f.write(uf.getbuffer())
                saved.append(uf.name)
                progress.progress((i + 1) / len(new_files), text=f"저장 중: {uf.name}")
            progress.empty()

            st.session_state["_uploaded_filenames"] = already_saved | set(saved)
            st.session_state["_last_saved"] = saved
            # 카운터 증가 → 위젯 리셋으로 파일 목록 제거
            st.session_state["_upload_counter"] = st.session_state.get("_upload_counter", 0) + 1
            st.rerun()

    # 업로드 완료 메시지 (고정 표시, 다음 업로드 시작 전까지 유지)
    if st.session_state.get("_last_saved") and not uploaded:
        names = ", ".join(st.session_state["_last_saved"])
        st.success(f"✓ {len(st.session_state['_last_saved'])}개 파일 저장됨: {names}")

    # ── 파일 목록 (항상 표시) ────────────────────────────────────────────
    parquet_files = sorted([
        f for f in os.listdir(data_dir)
        if f.endswith(".parquet") or f.endswith(".snappy.parquet")
           or f.endswith(".csv.gz") or f.endswith(".gz")
    ]) if os.path.isdir(data_dir) else []

    if not parquet_files:
        st.caption("업로드된 파일이 없습니다.")
    else:
        # ── 파일 선택 (분석용) ───────────────────────────────────────────
        selected_files = st.multiselect(
            "분석할 파일 선택 (복수 선택 시 합산)",
            options=parquet_files,
            default=parquet_files[:1],
            help="여러 파일 선택 시 레코드를 합산하여 분석합니다",
        )

        # ── 데이터 로드 / 삭제 버튼 (나란히) ────────────────────────────
        col_load, col_del = st.columns([1, 1])
        with col_load:
            load_btn = st.button("📥 데이터 로드", use_container_width=True, type="primary",
                                 disabled=not selected_files, key="load_btn_main")
        with col_del:
            del_btn = st.button("🗑️ 삭제", use_container_width=True, type="secondary",
                                disabled=not selected_files, key="del_btn_main")

        # 삭제 버튼 클릭 시 선택 파일을 session_state에 저장 (rerun 후에도 유지)
        if del_btn and selected_files:
            st.session_state["_pending_delete"] = selected_files

        # 데이터 로드 처리
        if load_btn and selected_files:
            with st.spinner(f"CUR 데이터 로딩 중... ({len(selected_files)}개 파일)"):
                from ri_sp_planner.models import NormalizedCURData

                all_records = []
                supp = None
                start_dates = []
                end_dates = []

                for fname in selected_files:
                    cur_part, supp_part = load_cur_file(os.path.join(data_dir, fname))
                    all_records.extend(cur_part.records)
                    start_dates.append(cur_part.start_date)
                    end_dates.append(cur_part.end_date)
                    if supp_part and supp_part.api_available:
                        supp = supp_part

                if len(selected_files) == 1:
                    cur, _ = load_cur_file(os.path.join(data_dir, selected_files[0]))
                else:
                    from ri_sp_planner.models import DataSourceType
                    cur = NormalizedCURData(
                        records=all_records,
                        start_date=min(start_dates),
                        end_date=max(end_dates),
                        source_type=DataSourceType.FILE_UPLOAD,
                        record_count=len(all_records),
                    )

                if supp is None:
                    try:
                        engine = DataIngestionEngine()
                        supp = engine.fetch_supplementary_data(cur)
                    except Exception:
                        supp = None

                cov, util, tl = run_analysis(cur, supp)
                st.session_state.cur_data      = cur
                st.session_state.supplementary = supp
                st.session_state.coverage      = cov
                st.session_state.utilization   = util
                st.session_state.timeline      = tl
                st.session_state.data_loaded   = True
                st.session_state.loaded_files  = selected_files
            st.success(f"✓ {cur.record_count:,}개 레코드 로드 완료 ({len(selected_files)}개 파일)")

        # 삭제 처리 (session_state에서 읽어서 처리)
        if st.session_state.get("_pending_delete"):
            files_to_del = st.session_state.pop("_pending_delete")
            deleted = []
            for fname in files_to_del:
                fpath = os.path.join(data_dir, fname)
                if os.path.exists(fpath):
                    os.remove(fpath)
                    deleted.append(fname)
            loaded = st.session_state.get("loaded_files", [])
            if any(f in loaded for f in deleted):
                st.session_state.data_loaded = False
                st.session_state.cur_data = None
                st.session_state.loaded_files = []
            cached = st.session_state.get("_uploaded_filenames", set())
            st.session_state["_uploaded_filenames"] = cached - set(deleted)
            if deleted:
                st.toast(f"✓ {len(deleted)}개 파일 삭제됨", icon="🗑️")
            st.rerun()

    st.divider()

    # --- 구매 전략 설정 ---
    st.subheader("🎯 구매 전략")

    strategy = st.radio(
        "전략",
        options=["MIXED", "RI_ONLY", "SP_ONLY"],
        format_func=lambda x: {
            "MIXED": "🔀 혼합 (RI + SP)",
            "RI_ONLY": "🏷️ Reserved Instances 위주",
            "SP_ONLY": "💳 Savings Plans 위주",
        }[x],
        horizontal=False,
    )

    target_coverage = st.slider(
        "목표 Coverage (%)",
        min_value=50,
        max_value=100,
        value=80,
        step=5,
        help="95% 초과 시 Unused commitment 비용이 높아질 수 있습니다.",
    )
    if target_coverage > 95:
        st.warning("⚠️ 95% 초과 시 waste 비용 위험이 높습니다. 권장 범위: 70~90%")

    st.divider()
    st.subheader("📅 약정 기간")
    term_opt = st.radio(
        "기간",
        options=["MIXED", "ONE_YEAR", "THREE_YEAR"],
        format_func=lambda x: {
            "MIXED": "혼합",
            "ONE_YEAR": "1년",
            "THREE_YEAR": "3년",
        }[x],
        horizontal=True,
    )

    st.subheader("💳 결제 옵션")
    payment_opt = st.radio(
        "결제",
        options=["MIXED", "ALL_UPFRONT", "PARTIAL_UPFRONT", "NO_UPFRONT"],
        format_func=lambda x: {
            "MIXED": "혼합",
            "ALL_UPFRONT": "전액 선불",
            "PARTIAL_UPFRONT": "일부 선불",
            "NO_UPFRONT": "선불 없음",
        }[x],
        horizontal=False,
    )

    st.subheader("🌏 대상 리전")
    all_regions = [
        "us-east-1", "us-east-2", "us-west-1", "us-west-2",
        "eu-west-1", "eu-west-2", "eu-central-1",
        "ap-northeast-1", "ap-northeast-2", "ap-southeast-1", "ap-southeast-2",
        "ap-south-1",
    ]
    target_regions = st.multiselect(
        "리전 선택",
        options=all_regions,
        default=["us-east-1", "us-west-2"],
    )

    st.divider()
    apply_btn = st.button("🔄 계획 생성", use_container_width=True, type="primary",
                          disabled=not st.session_state.data_loaded)

    st.divider()

    st.subheader("🤖 AI 설정")

    # Bedrock 모델 동적 조회
    with st.spinner("모델 목록 조회 중..."):
        available_models = fetch_bedrock_models()

    if available_models:
        # 텍스트 생성에 적합한 모델만 필터 (이미지/임베딩/rerank 제외)
        exclude_keywords = ["embed", "rerank", "image", "upscale", "inpaint", "erase", "outpaint", "style", "sketch", "structure", "background", "recolor", "transfer", "sonic", "pegasus", "marengo"]
        include_keywords = ["nova", "claude", "titan", "llama", "mistral", "qwen", "deepseek", "gemma", "jamba", "command", "kimi", "glm", "nemotron", "minimax", "palmyra", "devstral", "magistral", "ministral", "voxtral"]
        filtered = [
            m for m in available_models
            if (
                any(kw in m["id"].lower() for kw in include_keywords)
                and not any(kw in m["id"].lower() for kw in exclude_keywords)
            )
        ]
        if not filtered:
            filtered = available_models

        model_labels = [m["label"] for m in filtered]
        model_ids = [m["id"] for m in filtered]

        # 기본값: nova-pro 또는 첫 번째
        default_idx = 0
        for i, mid in enumerate(model_ids):
            if "nova-pro" in mid:
                default_idx = i
                break

        selected_idx = st.selectbox(
            "Bedrock 모델",
            options=range(len(model_labels)),
            format_func=lambda i: model_labels[i],
            index=default_idx,
            help="현재 AWS credential로 사용 가능한 모델 목록",
        )
        st.session_state.selected_model_id = model_ids[selected_idx]
        st.caption(f"ID: `{model_ids[selected_idx]}`")
    else:
        # 조회 실패 시 수동 입력
        st.warning("모델 목록 조회 실패. 직접 입력하세요.")
        manual_id = st.text_input(
            "Model ID 또는 ARN",
            value=st.session_state.get("selected_model_id", DEFAULT_MODEL_ID),
            help="예: amazon.nova-pro-v1:0 또는 us.anthropic.claude-3-5-haiku-20241022-v1:0",
        )
        st.session_state.selected_model_id = manual_id


# ── 계획 생성 ───────────────────────────────────────────────────────────
if apply_btn and st.session_state.data_loaded:
    prefs = UserPreferences(
        strategy=PurchaseStrategy[strategy],
        target_coverage_pct=Decimal(str(target_coverage)),
        term_preference=None if term_opt == "MIXED" else CommitmentTerm[term_opt],
        payment_preference=None if payment_opt == "MIXED" else PaymentOption[payment_opt],
        target_regions=target_regions or ["us-east-1"],
    )
    with st.spinner("구매 계획 생성 중..."):
        analysis, ai_available, ai_model, recommender_ref = build_plans(
            st.session_state.coverage,
            st.session_state.utilization,
            st.session_state.timeline,
            prefs,
            model_id=st.session_state.get("selected_model_id", "amazon.nova-pro-v1:0"),
            cur_data=st.session_state.get("cur_data"),
        )
    st.session_state.analysis = analysis
    st.session_state.plans = analysis.plans
    st.session_state.ai_available = ai_available
    st.session_state.ai_model = ai_model
    st.session_state._recommender_ref = recommender_ref
    st.session_state.pricing_used_fallback = recommender_ref.pricing_used_fallback
    st.session_state.navigate_to_plans = True  # 구매 계획 탭으로 이동 플래그
    # 계획 히스토리: 이미 있으면 새 버전 추가, 없으면 초기화
    from datetime import datetime as dt
    new_version = {
        "label": f"계획 v{len(st.session_state.plan_history) + 1}" if st.session_state.plan_history else "초기 계획",
        "plans": analysis.plans,
        "timestamp": dt.now().strftime("%H:%M:%S"),
        "trigger": "설정 변경 후 재생성" if st.session_state.plan_history else "규칙 기반 + AI 최적화",
        "model_id": ai_model,
    }
    if st.session_state.plan_history:
        st.session_state.plan_history.append(new_version)
        st.session_state.active_plan_version = len(st.session_state.plan_history) - 1
    else:
        st.session_state.plan_history = [new_version]
        st.session_state.active_plan_version = 0
    st.session_state.compare_version = None
    if not st.session_state.plan_history:
        st.session_state.chat_messages = []

# ── 메인 화면 ───────────────────────────────────────────────────────────
st.title("💰 RI/SP Purchase Planner")

if not st.session_state.data_loaded:
    st.info("👈 사이드바에서 CUR 파일을 선택하고 **데이터 로드** 버튼을 눌러주세요.")
    st.stop()

cur_data    = st.session_state.cur_data
coverage    = st.session_state.coverage
utilization = st.session_state.utilization
timeline    = st.session_state.timeline

if coverage is None:
    st.info("👈 사이드바에서 CUR 파일을 선택하고 **데이터 로드** 버튼을 눌러주세요.")
    st.stop()

# ── 데이터 기간 알림 ─────────────────────────────────────────────────────
from datetime import date as _today_date, timedelta as _timedelta
_today = _today_date.today()
_data_end = cur_data.end_date
_data_start = cur_data.start_date
_data_days = (_data_end - _data_start).days

# 데이터가 현재 날짜 기준 과거인지 확인 (30일 이상 지난 경우)
_days_since_end = (_today - _data_end).days
if _days_since_end > 30:
    st.warning(
        f"⚠️ 업로드된 CUR 데이터의 마지막 날짜가 {_data_end} 입니다 "
        f"(현재로부터 {_days_since_end}일 전). "
        f"최신 데이터를 업로드하면 더 정확한 분석이 가능합니다."
    )
elif _days_since_end > 7:
    st.info(
        f"ℹ️ CUR 데이터 기간: {_data_start} ~ {_data_end} "
        f"(현재로부터 {_days_since_end}일 전 데이터)"
    )

# 데이터가 30일 미만인 경우 경고
if _data_days < 30:
    st.warning(
        f"⚠️ 데이터 기간이 {_data_days}일로 30일 미만입니다. "
        f"Coverage 분석은 마지막 한달 기준으로 계산되므로 정확도가 제한될 수 있습니다. "
        f"최소 30일 이상의 데이터를 권장합니다."
    )

# ── 좌우 분할은 구매 계획 탭 안에서만 적용 ─────────────────────────────
# 탭 구성은 전체 너비로
tab_overview, tab_coverage, tab_plans, tab_timeline = st.tabs([
    "📊 Overview", "🔍 Coverage 분석", "📋 구매 계획", "📅 만료 타임라인"
])

# 계획 생성 후 구매 계획 탭으로 자동 이동 + chat 패널 열기
if st.session_state.get("navigate_to_plans"):
    st.session_state.navigate_to_plans = False
    st.markdown("""
    <script>
    (function() {
        function clickTab() {
            var tabs = window.parent.document.querySelectorAll('[data-baseweb="tab"]');
            if (tabs.length >= 3) {
                tabs[2].click();
            } else {
                setTimeout(clickTab, 100);
            }
        }
        setTimeout(clickTab, 300);
    })();
    </script>
    """, unsafe_allow_html=True)



# ════════════════════════════════════════════════════════════════════════
# TAB 1: Overview
# ════════════════════════════════════════════════════════════════════════
with tab_overview:
    col1, col2, col3, col4 = st.columns(4)

    total_cost = sum(float(c.total_cost) for c in coverage.values())
    total_od   = sum(float(c.on_demand_cost) for c in coverage.values())
    total_ri   = sum(float(c.ri_covered_cost) for c in coverage.values())
    total_sp   = sum(float(c.sp_covered_cost) for c in coverage.values())
    overall_cov = ((total_ri + total_sp) / total_cost * 100) if total_cost > 0 else 0

    col1.metric("총 비용", f"${total_cost:,.0f}")
    col2.metric("전체 Coverage", f"{overall_cov:.1f}%",
                delta=f"{overall_cov - target_coverage:.1f}% vs 목표 {target_coverage}%",
                delta_color="normal")
    col3.metric("On-Demand 비용", f"${total_od:,.0f}")
    col4.metric("분석 서비스 수", f"{len(coverage)}개")

    st.divider()

    # 서비스별 Coverage 바 차트
    st.subheader("서비스별 Coverage 현황")
    svc_names, od_costs, ri_costs, sp_costs = [], [], [], []
    for svc, cov in sorted(coverage.items(), key=lambda x: -float(x[1].total_cost)):
        label = RI_SUPPORTED_SERVICES.get(svc) or SP_SUPPORTED_SERVICES.get(svc) or svc
        # Serverless 사용량이 있으면 표기
        has_serverless = "serverless" in cov.breakdown_by_family
        if has_serverless:
            label = f"{label} (incl. Serverless)"
        svc_names.append(label)
        od_costs.append(float(cov.on_demand_cost))
        ri_costs.append(float(cov.ri_covered_cost))
        sp_costs.append(float(cov.sp_covered_cost))

    fig = go.Figure()
    fig.add_bar(name="On-Demand", x=svc_names, y=od_costs,
                marker_color="#ef4444")
    fig.add_bar(name="RI Covered", x=svc_names, y=ri_costs,
                marker_color="#3b82f6")
    fig.add_bar(name="SP Covered", x=svc_names, y=sp_costs,
                marker_color="#22c55e")
    fig.update_layout(
        barmode="stack",
        xaxis_title="서비스",
        yaxis_title="비용 ($)",
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
        height=380,
        margin=dict(t=40, b=40),
    )
    st.plotly_chart(fig, width="stretch", key="overview_bar")

    # Coverage % 게이지
    st.subheader("서비스별 Coverage 비율")
    cols = st.columns(min(len(coverage), 5))
    for i, (svc, cov) in enumerate(
        sorted(coverage.items(), key=lambda x: -float(x[1].total_cost))
    ):
        label = RI_SUPPORTED_SERVICES.get(svc) or SP_SUPPORTED_SERVICES.get(svc) or svc
        with cols[i % len(cols)]:
            fig_g = go.Figure(go.Indicator(
                mode="gauge+number",
                value=float(cov.total_coverage_pct),
                title={"text": label, "font": {"size": 12}},
                number={"suffix": "%", "font": {"size": 18}},
                gauge={
                    "axis": {"range": [0, 100]},
                    "bar": {"color": "#22c55e"},
                    "steps": [
                        {"range": [0, 50], "color": "#3f1f1f"},
                        {"range": [50, target_coverage], "color": "#3f3020"},
                        {"range": [target_coverage, 100], "color": "#1f3f2a"},
                    ],
                    "threshold": {
                        "line": {"color": "white", "width": 2},
                        "thickness": 0.75,
                        "value": target_coverage,
                    },
                },
            ))
            fig_g.update_layout(height=200, margin=dict(t=30, b=10, l=10, r=10))
            st.plotly_chart(fig_g, width="stretch", key=f"gauge_{svc}")


# ════════════════════════════════════════════════════════════════════════
# TAB 2: Coverage 분석
# ════════════════════════════════════════════════════════════════════════
with tab_coverage:
    st.subheader("서비스별 상세 Coverage")

    rows = []
    for svc, cov in coverage.items():
        # ComputeSavingsPlans는 실제 서비스가 아니라 SP 메타 행 — coverage 테이블에서 제외
        if svc == "ComputeSavingsPlans":
            continue
        label = RI_SUPPORTED_SERVICES.get(svc) or SP_SUPPORTED_SERVICES.get(svc) or svc
        has_serverless = "serverless" in cov.breakdown_by_family
        if has_serverless:
            label = f"{label} (Serverless)"
        rows.append({
            "서비스": label,
            "총 비용 ($/월)": float(cov.total_cost),
            "On-Demand ($/월)": float(cov.on_demand_cost),
            "RI 적용 ($/월)": float(cov.ri_covered_cost),
            "SP 적용 ($/월)": float(cov.sp_covered_cost),
            "RI Coverage (%)": float(cov.ri_coverage_pct),
            "SP Coverage (%)": float(cov.sp_coverage_pct),
            "전체 Coverage (%)": float(cov.total_coverage_pct),
        })

    df_cov = pd.DataFrame(rows).sort_values("총 비용 ($/월)", ascending=False)
    # 컬러 포맷
    def color_coverage(val):
        if val >= target_coverage:
            return "background-color: #1a3a2a; color: #4ade80"
        elif val >= 50:
            return "background-color: #3a2a10; color: #fbbf24"
        else:
            return "background-color: #3a1a1a; color: #f87171"

    styled = df_cov.style.format({
        "총 비용 ($/월)": "${:,.2f}",
        "On-Demand ($/월)": "${:,.2f}",
        "RI 적용 ($/월)": "${:,.2f}",
        "SP 적용 ($/월)": "${:,.2f}",
        "RI Coverage (%)": "{:.1f}%",
        "SP Coverage (%)": "{:.1f}%",
        "전체 Coverage (%)": "{:.1f}%",
    }).map(color_coverage, subset=["전체 Coverage (%)"])

    st.dataframe(styled, width="stretch", hide_index=True)

    # Utilization — ARN별 상세
    st.subheader("기존 RI/SP Utilization")

    # CUR에서 ARN별 utilization 계산
    from datetime import timedelta as _td_util
    _util_cutoff = cur_data.end_date - _td_util(days=30)

    arn_data: dict[str, dict] = {}  # arn -> {svc, type, family, instance_type, fee, used, ...}
    for r in cur_data.records:
        if r.usage_start_date.date() < _util_cutoff:
            continue
        arn = r.reservation_arn or r.savings_plan_arn
        if not arn:
            continue

        if arn not in arn_data:
            is_ri = r.reservation_arn is not None
            arn_data[arn] = {
                "arn": arn,
                "서비스": RI_SUPPORTED_SERVICES.get(r.product_code) or SP_SUPPORTED_SERVICES.get(r.product_code) or r.product_code,
                "유형": "RI" if is_ri else "SP",
                "Instance Family": r.instance_family or "-",
                "Instance Type": r.instance_type or "-",
                "fee": Decimal("0"),
                "used": Decimal("0"),
                "unused_native": Decimal("0"),
                "has_native_unused": False,
                "_max_used_cost": Decimal("0"),  # 가장 비용이 큰 instance 추적용
            }

        entry = arn_data[arn]
        # 사용량 행에서 instance 정보 업데이트 (비용이 가장 큰 instance 기준)
        if r.line_item_type in ("DiscountedUsage", "SavingsPlanCoveredUsage"):
            used_cost = r.ri_effective_cost or r.sp_effective_cost or r.unblended_cost
            if used_cost and used_cost > entry["_max_used_cost"]:
                if r.instance_family:
                    entry["Instance Family"] = r.instance_family
                if r.instance_type:
                    entry["Instance Type"] = r.instance_type
                entry["_max_used_cost"] = used_cost
        # RIFee 행: usage_type에서 instance 정보 추출 (예: APN2-HeavyUsage:db.r6g.large)
        elif r.line_item_type == "RIFee" and entry["Instance Type"] == "-":
            usage = r.usage_type or ""
            if ":" in usage:
                raw_type = usage.split(":")[-1]  # db.r6g.large
                # db. prefix 제거 (RDS), cache. prefix 제거 (ElastiCache)
                for prefix in ("db.", "cache."):
                    if raw_type.startswith(prefix):
                        raw_type = raw_type[len(prefix):]
                        break
                if "." in raw_type:
                    entry["Instance Family"] = raw_type.split(".")[0]
                    entry["Instance Type"] = raw_type
        # fee 집계
        if r.line_item_type in ("RIFee", "SavingsPlanRecurringFee"):
            entry["fee"] += r.unblended_cost
            # 네이티브 unused 필드
            if r.ri_unused_recurring_fee is not None or r.ri_unused_amortized_upfront_fee is not None:
                entry["has_native_unused"] = True
                entry["unused_native"] += (r.ri_unused_recurring_fee or Decimal("0")) + (r.ri_unused_amortized_upfront_fee or Decimal("0"))
            if r.sp_total_commitment_to_date is not None and r.sp_used_commitment is not None:
                entry["has_native_unused"] = True
                entry["unused_native"] += (r.sp_total_commitment_to_date - r.sp_used_commitment)
        # used 집계
        elif r.line_item_type == "DiscountedUsage":
            entry["used"] += (r.ri_effective_cost or r.unblended_cost)
        elif r.line_item_type == "SavingsPlanCoveredUsage":
            entry["used"] += (r.sp_effective_cost or r.unblended_cost)

    util_rows = []
    for arn, d in arn_data.items():
        fee = d["fee"]
        used = d["used"]
        if fee > 0:
            util_pct = min(float(used / fee * 100), 100.0)
            unused = float(max(fee - used, Decimal("0")))
        elif used > 0:
            util_pct = 100.0
            unused = 0.0
        else:
            util_pct = 0.0
            unused = 0.0

        # 네이티브 unused가 있으면 우선 사용
        if d["has_native_unused"]:
            unused = float(d["unused_native"])

        util_rows.append({
            "서비스": d["서비스"],
            "유형": d["유형"],
            "Instance Family": d["Instance Family"],
            "Instance Type": d["Instance Type"],
            "ARN": arn,
            "Utilization (%)": util_pct,
            "Unused ($)": unused,
        })

    if util_rows:
        df_util = pd.DataFrame(util_rows).sort_values(["서비스", "유형", "Utilization (%)"], ascending=[True, True, False])
        st.dataframe(
            df_util.style.format({
                "Utilization (%)": "{:.1f}%",
                "Unused ($)": "${:,.2f}",
            }),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("Utilization 데이터가 없습니다.")


# ════════════════════════════════════════════════════════════════════════
# TAB 3: 구매 계획
# ════════════════════════════════════════════════════════════════════════
with tab_plans:
    if not st.session_state.plans:
        st.info("👈 사이드바에서 조건을 설정하고 **계획 생성** 버튼을 눌러주세요.")
    else:
        # Pricing API fallback 경고
        if st.session_state.get("pricing_used_fallback"):
            st.warning(
                "⚠️ 일부 항목에서 AWS Pricing API 조회가 실패하여 **대략적인 할인율**을 사용했습니다. "
                "해당 항목의 월 절감액과 ROI는 실제와 다를 수 있습니다."
            )
        # ── 계획 내용(좌) + AI Chat(우) 2컬럼 ──────────────────────────
        plans_col, ai_col = st.columns([3, 1], gap="medium")

        # ── 우측: AI Chat 패널 ───────────────────────────────────────────
        with ai_col:
            st.markdown("### 🤖 AI 어드바이저")
            if st.session_state.get("ai_available"):
                st.caption(f"모델: `{st.session_state.get('selected_model_id', st.session_state.get('ai_model', ''))}`")
            else:
                st.warning("AI 비활성")

            # 대화 히스토리
            chat_msgs = st.session_state.get("chat_messages", [])
            chat_container = st.container(height=480)
            with chat_container:
                if not chat_msgs:
                    st.markdown("""
                    **💡 이런 것들을 물어보세요:**
                    - 계획 추천 이유
                    - 조건 변경 최적화
                    - 절감액 시뮬레이션
                    """)
                for msg in chat_msgs:
                    display = msg["content"]
                    if "```plan_update" in display:
                        display = display[:display.find("```plan_update")].strip()
                        msg_idx = chat_msgs.index(msg)
                        if any(h.get("chat_msg_idx") == msg_idx for h in st.session_state.get("plan_history", [])):
                            display += "\n\n✅ *새 계획이 반영되었습니다.*"
                    with st.chat_message(msg["role"]):
                        st.markdown(display)

            # 입력창
            user_input = st.chat_input("질문하거나 최적화를 요청하세요...", key="plan_chat_input")

            if user_input and st.session_state.get("analysis"):
                st.session_state.setdefault("chat_messages", []).append({"role": "user", "content": user_input})

                from ri_sp_planner.ai_advisor import BedrockAIAdvisor
                advisor = BedrockAIAdvisor(
                    model_id=st.session_state.get("selected_model_id", DEFAULT_MODEL_ID)
                )
                with st.spinner("AI 응답 중..."):
                    current_plans = (
                        st.session_state.plan_history[st.session_state.active_plan_version]["plans"]
                        if st.session_state.plan_history else st.session_state.plans or []
                    )
                    response_text, new_plans = advisor.chat(
                        user_message=user_input,
                        conversation_history=st.session_state.chat_messages[:-1],
                        analysis=st.session_state.analysis,
                        current_plans=current_plans,
                        cur_data=st.session_state.get("cur_data"),
                    )

                if new_plans:
                    from datetime import datetime as _dt
                    import json as _json
                    # response_text에 trigger 정보가 포함됨
                    trigger = "AI 추천"
                    for line in response_text.split("\n"):
                        if "**새 계획 생성 완료**" in line:
                            trigger = line.split("—")[-1].strip() if "—" in line else "AI 추천"
                            break
                    ai_msg_idx = len(st.session_state.chat_messages)
                    st.session_state.chat_messages.append({"role": "assistant", "content": response_text})
                    st.session_state.plan_history.append({
                        "label": f"v{len(st.session_state.plan_history)+1}: {trigger}",
                        "plans": new_plans,
                        "timestamp": _dt.now().strftime("%H:%M:%S"),
                        "trigger": trigger,
                        "chat_msg_idx": ai_msg_idx,
                        "model_id": st.session_state.get("selected_model_id", ""),
                    })
                    st.session_state.active_plan_version = len(st.session_state.plan_history) - 1
                else:
                    st.session_state.chat_messages.append({"role": "assistant", "content": response_text})

                st.rerun()

        # ── 좌측: 계획 내용 ──────────────────────────────────────────────
        with plans_col:
            # ── 버전 선택 & 비교 UI ──────────────────────────────────────
            history = st.session_state.plan_history
            if history:
                ver_cols = st.columns([2, 2, 1])
                with ver_cols[0]:
                    version_labels = [f"{h['label']} ({h['timestamp']})" for h in history]
                    active_idx = st.selectbox(
                        "현재 표시 버전",
                        options=range(len(history)),
                        format_func=lambda i: version_labels[i],
                        index=min(st.session_state.active_plan_version, len(history)-1),
                        key="active_version_select",
                    )
                    st.session_state.active_plan_version = active_idx
                with ver_cols[1]:
                    compare_options = [None] + list(range(len(history)))
                    compare_idx = st.selectbox(
                        "비교 버전 (선택)",
                        options=compare_options,
                        format_func=lambda i: "비교 안 함" if i is None else version_labels[i],
                        index=0,
                        key="compare_version_select",
                    )
                    st.session_state.compare_version = compare_idx
                with ver_cols[2]:
                    st.caption(f"총 {len(history)}개 버전")

            # 현재 표시할 계획
            active_ver = min(
                st.session_state.active_plan_version,
                len(history) - 1 if history else 0
            )
            plans = history[active_ver]["plans"] if history else (st.session_state.plans or [])
            compare_ver = st.session_state.compare_version
            compare_plans = history[compare_ver]["plans"] if (
                compare_ver is not None and compare_ver != active_ver and compare_ver < len(history)
            ) else None

            # ── 버전 비교 (AI 분석) ──────────────────────────────────────
            if compare_plans:
                st.subheader("🔄 버전 비교")

                cur_label = history[active_ver]['label']
                cmp_label = history[compare_ver]['label']

                # 숫자 요약 테이블
                cmp_rows = []
                all_plan_names = list({p.plan_name for p in plans + compare_plans})
                for pname in all_plan_names:
                    cur_p = next((p for p in plans if p.plan_name == pname), None)
                    cmp_p = next((p for p in compare_plans if p.plan_name == pname), None)
                    cur_cost = float(cur_p.total_annual_cost) if cur_p else 0
                    cmp_cost = float(cmp_p.total_annual_cost) if cmp_p else 0
                    cur_save = sum(float(i.monthly_savings)*12 for i in cur_p.items) if cur_p else 0
                    cmp_save = sum(float(i.monthly_savings)*12 for i in cmp_p.items) if cmp_p else 0
                    cost_diff = cur_cost - cmp_cost
                    save_diff = cur_save - cmp_save
                    cmp_rows.append({
                        "플랜": pname,
                        f"구매비용 ({cur_label})": f"${cur_cost:,.0f}",
                        f"구매비용 ({cmp_label})": f"${cmp_cost:,.0f}",
                        "비용 차이": f"{'▼' if cost_diff < 0 else '▲'} ${abs(cost_diff):,.0f}",
                        f"절감액 ({cur_label})": f"${cur_save:,.0f}",
                        f"절감액 ({cmp_label})": f"${cmp_save:,.0f}",
                        "절감 차이": f"{'▲' if save_diff > 0 else '▼'} ${abs(save_diff):,.0f}",
                        "항목 수": f"{len(cur_p.items) if cur_p else 0} → {len(cmp_p.items) if cmp_p else 0}",
                    })
                st.dataframe(pd.DataFrame(cmp_rows), width="stretch", hide_index=True)

                # AI 분석
                compare_cache_key = f"compare_{active_ver}_{compare_ver}"
                if st.session_state.get("_compare_cache_key") != compare_cache_key:
                    if st.button("🤖 AI 차이 분석", key="ai_compare_btn", type="primary"):
                        from ri_sp_planner.ai_advisor import BedrockAIAdvisor
                        advisor = BedrockAIAdvisor(
                            model_id=st.session_state.get("selected_model_id", DEFAULT_MODEL_ID)
                        )
                        with st.spinner("AI가 두 버전을 비교 분석 중..."):
                            analysis_text = advisor.compare_plan_versions(
                                current_plans=plans,
                                compare_plans=compare_plans,
                                current_label=cur_label,
                                compare_label=cmp_label,
                            )
                        st.session_state["_compare_analysis"] = analysis_text
                        st.session_state["_compare_cache_key"] = compare_cache_key
                        st.rerun()

                if st.session_state.get("_compare_cache_key") == compare_cache_key:
                    analysis_text = st.session_state.get("_compare_analysis", "")
                    if analysis_text:
                        try:
                            import markdown as md_lib
                            html_content = md_lib.markdown(analysis_text, extensions=["nl2br"])
                        except ImportError:
                            # markdown 라이브러리 없으면 줄바꿈만 처리
                            html_content = analysis_text.replace("\n", "<br>")

                        st.markdown(
                            f'<div style="background:#1a1d2e; border:1px solid #2d3250; '
                            f'border-radius:8px; padding:16px; margin-top:8px; '
                            f'color:#e2e8f0; font-size:0.9rem; line-height:1.7;">'
                            f'<div style="font-size:0.85rem; color:#94a3b8; margin-bottom:8px;">🤖 AI 비교 분석</div>'
                            f'{html_content}'
                            f'</div>',
                            unsafe_allow_html=True,
                        )

                st.divider()

            # AI 상태 표시 (현재 선택된 버전의 모델 표시)
            version_model = history[active_ver].get("model_id", st.session_state.get("ai_model", ""))
            if st.session_state.ai_available:
                st.success(f"🤖 AI 최적화 적용됨 — 모델: `{version_model}`")
            else:
                st.warning("⚠️ AI 최적화 비활성 (Bedrock 연결 불가) — 규칙 기반 플랜 사용 중")

            # 계획 비교 요약
            st.subheader("📊 계획 비교")
            plan_cols = st.columns(3)
            plan_icons = ["🔀", "💰", "⚖️"]
            plan_colors = ["#3b82f6", "#ef4444", "#22c55e"]

            for i, (plan, col, icon, color) in enumerate(
                zip(plans, plan_cols, plan_icons, plan_colors)
            ):
                with col:
                    total_savings_items = sum(float(item.monthly_savings) * 12 for item in plan.items)
                    annual_cost = float(plan.total_annual_cost)
                    roi_pct = f"{(total_savings_items / annual_cost * 100):.1f}%" if annual_cost > 0 else "N/A"
                    desc_parts = plan.plan_description.split("\n\n💡 AI: ", 1)
                    base_desc = desc_parts[0]
                    ai_note = desc_parts[1] if len(desc_parts) > 1 else ""
                    st.markdown(f"""
                    <div style="border:1px solid {color}; border-radius:8px; padding:16px; margin-bottom:8px;">
                        <div style="font-size:1.1rem; font-weight:700; color:{color};">
                            {icon} {plan.plan_name}
                        </div>
                        <div style="font-size:0.8rem; color:#aaa; margin-bottom:12px;">
                            {base_desc}
                        </div>
                        <div style="display:flex; gap:16px; margin-bottom:8px;">
                            <div>
                                <div style="font-size:1.2rem; font-weight:700;">${float(plan.total_annual_cost):,.0f}</div>
                                <div style="font-size:0.75rem; color:#aaa;">연간 구매비용</div>
                            </div>
                            <div>
                                <div style="font-size:1.2rem; font-weight:700; color:#22c55e;">${total_savings_items:,.0f}</div>
                                <div style="font-size:0.75rem; color:#aaa;">연간 절감액</div>
                            </div>
                        </div>
                        <div style="font-size:0.85rem;">
                            구매 항목: <b>{len(plan.items)}개</b>
                            &nbsp;|&nbsp; ROI: <b>{roi_pct}</b>
                        </div>
                        {f'<div style="margin-top:10px; font-size:0.78rem; color:#94a3b8; border-top:1px solid #2d3250; padding-top:8px;">💡 {ai_note}</div>' if ai_note else ""}
                    </div>
                    """, unsafe_allow_html=True)

            st.divider()

            # 계획 선택 탭
            plan_tab1, plan_tab2, plan_tab3 = st.tabs([
                f"⚖️ {plans[0].plan_name}",
                f"💰 {plans[1].plan_name}",
                f"🔀 {plans[2].plan_name}",
            ])

            def render_plan(plan, plan_key: str):
                if not plan.items:
                    st.info("이 조건에서는 추가 구매가 필요하지 않습니다.")
                    return

                item_rows = []
                for item in plan.items:
                    label = RI_SUPPORTED_SERVICES.get(item.service) or \
                            SP_SUPPORTED_SERVICES.get(item.service) or item.service
                    commitment_label = item.commitment_type.value
                    if item.commitment_type.value == "redshift_serverless_reservation":
                        commitment_label = "redshift_serverless_reservation (RPU)"
                    item_rows.append({
                        "서비스": label,
                        "유형": commitment_label,
                        "Instance Type": item.instance_type or "-",
                        "OS": item.operating_system or "-",
                        "Tenancy": item.tenancy or "-",
                        "Size Flex": "✓" if item.size_flexible else "-",
                        "기간": item.term.value,
                        "결제": item.payment_option.value,
                        "리전": item.region,
                        "수량": item.quantity,
                        "할인율": f"{float(item.discount_rate or 0)*100:.1f}%" if item.discount_rate else "-",
                        "월 구매비용 ($)": float(item.monthly_cost),
                        "연 구매비용 ($)": float(item.monthly_cost * 12),
                        "월 절감액 ($)": float(item.monthly_savings),
                        "연 절감액 ($)": float(item.monthly_savings * 12),
                        "구매일": item.purchase_month,
                    })

                df_items = pd.DataFrame(item_rows)
                st.markdown("**구매 항목 목록**")
                selection = st.dataframe(
                    df_items.style.format({
                        "월 구매비용 ($)": "${:,.2f}",
                        "연 구매비용 ($)": "${:,.2f}",
                        "월 절감액 ($)": "${:,.2f}",
                        "연 절감액 ($)": "${:,.2f}",
                    }),
                    width="stretch",
                    hide_index=True,
                    on_select="rerun",
                    selection_mode="multi-row",
                    key=f"items_table_{plan_key}",
                )

                # ── 구매 CLI 생성 ──────────────────────────────────────────
                selected_rows = selection.selection.rows if selection else []
                if st.button("🖥️ 구매 CLI 생성", key=f"cli_btn_{plan_key}", use_container_width=True):
                    if not selected_rows:
                        st.warning("테이블에서 CLI를 생성할 항목을 선택해 주세요.")
                    elif not st.session_state.get("ai_available"):
                        st.warning("AI 어드바이저가 비활성 상태입니다.")
                    else:
                        selected_items = [plan.items[i] for i in selected_rows]
                        items_desc = []
                        for item in selected_items:
                            items_desc.append(
                                f"- service={item.service}, type={item.commitment_type.value}, "
                                f"instance_type={item.instance_type or 'N/A'}, "
                                f"instance_family={item.instance_family or 'N/A'}, "
                                f"os={item.operating_system or 'Linux'}, "
                                f"tenancy={item.tenancy or 'Shared'}, "
                                f"term={item.term.value}, payment={item.payment_option.value}, "
                                f"region={item.region}, quantity={item.quantity}, "
                                f"monthly_cost=${float(item.monthly_cost):.2f}, "
                                f"hourly_commitment=${float(item.hourly_commitment):.4f}"
                            )
                        cli_prompt = f"""Generate AWS CLI commands to purchase the following RI/SP items.

For each item, generate the appropriate AWS CLI command:
- Standard/Convertible RI: `aws ec2 purchase-reserved-instances-offering` (EC2) or equivalent for RDS/ElastiCache/OpenSearch/Redshift
- Compute/EC2 Instance SP: `aws savingsplans create-savings-plan` with --commitment (use hourly_commitment value)
- Database SP: `aws savingsplans create-savings-plan` with appropriate type and --commitment (use hourly_commitment value)
- SageMaker SP: `aws savingsplans create-savings-plan` with SageMaker type and --commitment (use hourly_commitment value)

Include all necessary parameters (instance type, term, payment option, region, quantity, offering ID placeholder).
Add comments explaining each command.
For RI, include a note that the user needs to find the correct offering ID first using `describe-reserved-instances-offerings`.

Items:
{chr(10).join(items_desc)}

Respond with ONLY the CLI commands as a bash script (no JSON, no explanation outside comments).
Use Korean comments."""

                        with st.spinner("CLI 생성 중..."):
                            from ri_sp_planner.ai_advisor import BedrockAIAdvisor
                            advisor = BedrockAIAdvisor(model_id=st.session_state.get("selected_model_id", "amazon.nova-pro-v1:0"))
                            try:
                                cli_text = advisor._invoke_bedrock(cli_prompt, "cli_generation")
                                # 마크다운 코드블록 제거 (AI가 ```bash ... ``` 로 감쌀 수 있음)
                                cleaned = cli_text.strip()
                                if cleaned.startswith("```"):
                                    cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned[3:]
                                if cleaned.endswith("```"):
                                    cleaned = cleaned[:-3]
                                st.code(cleaned.strip(), language="bash")
                            except Exception as e:
                                st.error(f"CLI 생성 실패: {e}")

                col_pie, col_tl = st.columns([1, 2])
                with col_pie:
                    type_cost = df_items.groupby("유형")["연 구매비용 ($)"].sum().reset_index()
                    fig_pie = px.pie(
                        type_cost, names="유형", values="연 구매비용 ($)",
                        title="유형별 구매비용 비중", hole=0.4,
                    )
                    fig_pie.update_layout(
                        height=220, margin=dict(t=30, b=0, l=0, r=0),
                        legend=dict(orientation="v", font=dict(size=10)),
                        title_font_size=12,
                    )
                    st.plotly_chart(fig_pie, width="stretch", key=f"pie_{plan_key}")

                with col_tl:
                    if plan.monthly_purchase_timeline:
                        tl_rows = [
                            {"구매일": d, "월 비용 ($)": sum(float(i.monthly_cost) for i in its)}
                            for d, its in sorted(plan.monthly_purchase_timeline.items())
                        ]
                        df_tl = pd.DataFrame(tl_rows)
                        fig_bar = px.bar(
                            df_tl, x="구매일", y="월 비용 ($)",
                            title="구매 타임라인 (일자별)",
                            color_discrete_sequence=["#3b82f6"], text="월 비용 ($)",
                        )
                        fig_bar.update_traces(texttemplate="$%{text:,.0f}", textposition="outside")
                        fig_bar.update_layout(
                            height=220, margin=dict(t=30, b=40, l=10, r=10),
                            xaxis=dict(type="category", tickangle=-30, title=""),
                            yaxis_title="월 비용 ($)", title_font_size=12,
                        )
                        st.plotly_chart(fig_bar, width="stretch", key=f"bar_{plan_key}")

                if plan.coverage_results:
                    st.markdown("**서비스별 예상 Coverage**")
                    cov_rows = []
                    for cr in plan.coverage_results:
                        lbl = RI_SUPPORTED_SERVICES.get(cr.service) or \
                              SP_SUPPORTED_SERVICES.get(cr.service) or cr.service
                        cov_rows.append({
                            "서비스": lbl,
                            "현재 Coverage (%)": float(cr.current_coverage_pct),
                            "예상 Coverage (%)": float(cr.projected_coverage_pct),
                            "Unused 비용 ($)": float(cr.unused_commitment_cost),
                        })
                    st.dataframe(
                        pd.DataFrame(cov_rows).style.format({
                            "현재 Coverage (%)": "{:.1f}%",
                            "예상 Coverage (%)": "{:.1f}%",
                            "Unused 비용 ($)": "${:,.2f}",
                        }),
                        width="stretch", hide_index=True,
                    )

                    # ── Instance Family 드릴다운 ──────────────────────────
                    with st.expander("📊 Instance Family별 상세 Coverage", expanded=False):
                        # 각 플랜별 독립적인 family coverage 데이터 사용
                        fam_additional = getattr(plan, "_family_coverage", {})

                        # plan의 coverage_results에서 서비스 목록 가져오기
                        plan_services = {cr.service for cr in plan.coverage_results}

                        family_rows = []
                        for cr in plan.coverage_results:
                            svc_cov = coverage.get(cr.service)
                            if not svc_cov:
                                continue
                            lbl = RI_SUPPORTED_SERVICES.get(cr.service) or \
                                  SP_SUPPORTED_SERVICES.get(cr.service) or cr.service

                            for fam, fc in sorted(
                                svc_cov.breakdown_by_family.items(),
                                key=lambda x: -float(x[1].total_cost)
                            ):
                                if fam == "serverless" or float(fc.total_cost) <= 0:
                                    continue
                                current_fam_pct = float(fc.coverage_pct)
                                # AWS 적용 우선순위 기반 추가 커버 비용
                                additional_covered = float(fam_additional.get((cr.service, fam), 0))
                                total_fam_cost = float(fc.total_cost)
                                if total_fam_cost > 0 and additional_covered > 0:
                                    additional = (additional_covered / total_fam_cost) * 100
                                    projected_fam_pct = current_fam_pct + additional
                                else:
                                    projected_fam_pct = current_fam_pct

                                family_rows.append({
                                    "서비스": lbl,
                                    "Instance Family": fam,
                                    "대표 Instance": fc.representative_instance_type or "-",
                                    "총 비용 ($/월)": float(fc.total_cost),
                                    "On-Demand ($/월)": float(fc.on_demand_cost),
                                    "현재 Coverage (%)": current_fam_pct,
                                    "예상 Coverage (%)": projected_fam_pct,
                                })

                        if family_rows:
                            df_fam = pd.DataFrame(family_rows).sort_values(["서비스", "총 비용 ($/월)"], ascending=[True, False])
                            st.dataframe(
                                df_fam.style.format({
                                    "총 비용 ($/월)": "${:,.2f}",
                                    "On-Demand ($/월)": "${:,.2f}",
                                    "현재 Coverage (%)": "{:.1f}%",
                                    "예상 Coverage (%)": "{:.1f}%",
                                }),
                                width="stretch", hide_index=True,
                            )
                        else:
                            st.info("Instance Family 데이터가 없습니다.")

            with plan_tab1:
                render_plan(plans[0], "balanced")
            with plan_tab2:
                render_plan(plans[1], "cost")
            with plan_tab3:
                render_plan(plans[2], "flex")


# ════════════════════════════════════════════════════════════════════════
# TAB 4: 만료 타임라인
# ════════════════════════════════════════════════════════════════════════
with tab_timeline:
    st.subheader("📅 기존 RI/SP 만료 타임라인")

    # 향후 6개월(180일) 이내 만료 예정 항목만 표시 (이미 만료된 항목 제외)
    future_commitments = [
        ec for ec in timeline.commitments
        if 0 < ec.days_until_expiry <= 180
    ]

    if not future_commitments:
        st.info("향후 6개월 이내 만료 예정인 RI/SP가 없습니다.")
    else:
        exp_rows = []
        from datetime import timedelta as _td
        _cutoff = cur_data.end_date - _td(days=30)

        for ec in future_commitments:
            c = ec.commitment
            label = RI_SUPPORTED_SERVICES.get(c.service) or \
                    SP_SUPPORTED_SERVICES.get(c.service) or c.service

            # ARN별 utilization 계산 (CUR 기반)
            arn_used = Decimal("0")
            arn_fee = Decimal("0")
            for r in cur_data.records:
                if r.usage_start_date.date() < _cutoff:
                    continue
                if c.arn and (r.reservation_arn == c.arn or r.savings_plan_arn == c.arn):
                    if r.line_item_type == "DiscountedUsage":
                        arn_used += (r.ri_effective_cost or r.unblended_cost)
                    elif r.line_item_type == "SavingsPlanCoveredUsage":
                        arn_used += (r.sp_effective_cost or r.unblended_cost)
                    elif r.line_item_type in ("RIFee", "SavingsPlanRecurringFee"):
                        arn_fee += r.unblended_cost

            if arn_fee > 0:
                arn_util = min(float(arn_used / arn_fee * 100), 100.0)
            elif arn_used > 0:
                arn_util = 100.0
            else:
                arn_util = 0.0

            exp_rows.append({
                "서비스": label,
                "유형": c.commitment_type.value,
                "ARN": c.arn if c.arn else "-",
                "만료일": c.end_date.strftime("%Y-%m-%d"),
                "만료까지 (일)": ec.days_until_expiry,
                "월 비용 ($)": float(c.monthly_cost),
                "Utilization (%)": arn_util,
                "리전": c.region,
            })

        df_exp = pd.DataFrame(exp_rows).sort_values("만료까지 (일)")

        # 만료 타임라인 차트
        fig_tl = px.scatter(
            df_exp,
            x="만료일",
            y="서비스",
            size="월 비용 ($)",
            color="만료까지 (일)",
            color_continuous_scale="RdYlGn_r",
            title="만료 타임라인 — 향후 6개월 (원 크기 = 월 비용)",
            hover_data=["유형", "리전", "월 비용 ($)"],
        )
        fig_tl.update_layout(height=350, margin=dict(t=40, b=40))
        st.plotly_chart(fig_tl, width="stretch", key="timeline_scatter")

        st.dataframe(
            df_exp.style.format({
                "월 비용 ($)": "${:,.2f}",
                "Utilization (%)": "{:.1f}%",
            }),
            width="stretch",
            hide_index=True,
        )

    # 데이터 기간 정보
    st.divider()
    loaded_files_str = ", ".join(st.session_state.get("loaded_files", [])) or "-"
    st.caption(
        f"📁 파일: {loaded_files_str}  |  "
        f"📅 데이터 기간: {cur_data.start_date} ~ {cur_data.end_date}  |  "
        f"📝 레코드 수: {cur_data.record_count:,}개"
    )
