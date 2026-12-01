# ------------------------------------------------------------------------
# Metrics
# ------------------------------------------------------------------------

METRIC_GROUPS = ("achieved_clk", "area", "cc", "dynamic_power", "mtl")

AREA_METRICS = ("bram", "dsp", "ff", "lut")

METRICS = ("achieved_clk", "bram", "cc", "dsp", 
           "dynamic_power", "ff", "lut")

EXTENDED_METRICS = tuple(
    sorted(METRICS + ("edp", "energy", "latency"))
)

METRICS_MAP = {
    "area": AREA_METRICS,
    "mtl": EXTENDED_METRICS,
    **{m: (m,) for m in ("achieved_clk", "cc", "dynamic_power")}
}

MEM_AREA = ("bram", "ff", "lut")
COMPUTE_AREA = ("dsp", "ff", "lut")

# Resources available on the target device (xcu50-fsvh2104-2-e)
AVAILABLE_RESOURCES = {
    "lut": 871680, "ff": 1743360, "dsp": 5952, "bram": 2688
}

DEFAULT_TARGET_CP = 8.0  # Default target clock period in ns

BRAM_18K_BITS = 18432
LUTRAM_THRESHOLD = 1024

# ------------------------------------------------------------------------
# Directives and benchmarks
# ------------------------------------------------------------------------

DIRECTIVES = ("array_partition", "loop_flatten", "loop_merge", 
              "pipeline", "unroll")

BENCHMARKS = ("ADPCM", "AES", "BACKPROP", "GEMM", "GRAMSCHMIDT", 
              "GSM", "KNN", "SHA", "STENCIL3D", "TRANS_FFT")

# ------------------------------------------------------------------------
# IR and CDFG
# ------------------------------------------------------------------------

ARITH_OPS = (
    "add", "sub", "mul", "udiv", "sdiv", 
    "urem", "srem", "ashr",
    "fadd", "fsub", "fmul", "fdiv", "frem", 
    "fsqrt", "frsqrt", "fexp", "flog", "frecip",
    "dadd", "dsub", "dmul", "ddiv", "drem", 
    "dsqrt", "drsqrt", "dexp", "dlog", "drecip",
    "hadd", "hsub", "hdiv", "hmul", "hsqrt", 
    "facc", "fmacc", "fmadd"
)
LOGIC_CMP_MUX_OPS = (
    "and", "or", "xor", "shl", "lshr", 
    "icmp", "fcmp", "dcmp", 
    "select", "mux", "sparsemux"
)
OPTYPE_MAP = {
    **{op: "optype_arith" for op in ARITH_OPS},
    **{op: "optype_logic" for op in LOGIC_CMP_MUX_OPS},
    **{op: "optype_control" for op in ("br", "switch", "ret", "call", "phi")},
    **{op: "optype_read" for op in ("load", "read")},
    **{op: "optype_write" for op in ("store", "write")},
    "getelementptr": "optype_gep",
    "other": "optype_other"
}
OPTYPES = sorted(list(set(OPTYPE_MAP.values())))

OPS_TO_TRIM = {
    "bitcast", "zext", "sext", "trunc",
    "inttoptr", "ptrtoint",
    "bitconcatenate", "bitselect", "partselect", 
    "insertvalue", "extractvalue"
}

FP_OUTPUT_OPS = {
    "fadd", "fsub", "fmul", "fdiv", "frem", 
    "fsqrt", "frsqrt", "fexp", "flog", "frecip",
    "dadd", "dsub", "dmul", "ddiv", "drem", 
    "dsqrt", "drsqrt", "dexp", "dlog", "drecip",
    "hadd", "hsub", "hdiv", "hmul", "hsqrt", 
    "facc", "fmacc", "fmadd", "fpext", "dext",
    "sitofp", "sitodp", "uitofp", "uitodp"
}
MEM_ACCESS_OPS = {"load", "store", "read", "write"}

# ------------------------------------------------------------------------
# Features
# ------------------------------------------------------------------------

FEATURES_TO_LOG_SCALE = {
    *{f"anchor_{m}" for m in AREA_METRICS},
    "bitwidth", "array_size", "region_latency", 
    "max_reads_in_iter", "max_writes_in_iter",
    "trip_count", "resmii", "recmii", 
    "unroll_factor", "part_factor", "part_size", 
    "part_bitsize", "estimated_bram"
}

# ------------------------------------------------------------------------
# Paths
# ------------------------------------------------------------------------

BENCHMARK_INFO_PATH = "data/benchmark_info.json"
PERFECT_NESTS_PASS_PATH = "./passes/build/PerfectNests/ExtractPerfectNests.so"
ARRAY_PROFILER_PASS_PATH = "./passes/build/ArrayProfiler/ArrayProfiler.so"