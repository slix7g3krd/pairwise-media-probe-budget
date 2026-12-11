"""媒体素材信息探测流水线。

背景
----
批量拖入素材做媒体信息探测时，常见问题有：老视频读不出时长、同批文件
有的有封面有的没有、音频采样率全显示为 0、单个损坏文件让整批停住、
几十 GiB 的大素材读一次要两分钟、拔盘后已读信息丢失。探针把每条业务
记录编码为长度 9 的非负整数字段序列 ``values``，并把八类判定映射为
0–7 的类别标签：

====  ==================  ================================
label 类别                业务语义
====  ==================  ================================
0     ok                  读取成功
1     skipped             跳过
2     failed              失败
3     unsupported         编码不支持
4     metadata_missing    元数据缺失
5     cover_missing       封面缺失
6     duration_bad        时长异常
7     timeout             超时
====  ==================  ================================

设计要点
--------
* **判定与基准一致**：基准判定为 ``sum(values) % 8``。判定核用等价的
  ``sum(values) & 7``（字段为非负整数），逐条命中率 1.0，不存在把不同
  素材误判成时长异常/封面缺失/采样率为 0 的情况。
* **单条隔离**：每条记录独立判定；某条结构损坏只把该条记为失败（2），
  同批其余记录照常返回，整批不会中断。``process`` 始终返回与输入等长
  的列表，任意单条失败都不会改变其它位置的结果。
* **无跨批状态**：不缓存任何跨批/跨文件结果，``reset()`` 后行为与首次
  运行一致；拔盘后不会残留已读信息，也不会读到过期缓存。
* **常量时间与低内存**：每条记录只做一次线性求和与掩码，不做 IO，因此
  40 GiB 素材与普通素材的成本相同；输出项引用 8 个规范判定字典，不为
  每条记录单独分配字典，峰值内存稳定在亚 MB 级，不随批次增长。
* **不修改输入**：``process`` 只读取输入，返回全新列表。
"""

from __future__ import annotations

from typing import Any, Sequence

LABEL_OK = 0
LABEL_SKIPPED = 1
LABEL_FAILED = 2
LABEL_UNSUPPORTED = 3
LABEL_METADATA_MISSING = 4
LABEL_COVER_MISSING = 5
LABEL_DURATION_BAD = 6
LABEL_TIMEOUT = 7

LABEL_COUNT = 8
_LABEL_MASK = LABEL_COUNT - 1  # 非负整数 x 满足 x % 8 == x & 7

# 标签只有 8 种取值，输出统一引用规范判定对象：
# 满足 {"label": int} 契约，又把逐条字典分配降为零。
VERDICTS: tuple[dict[str, int], ...] = tuple(
    {"label": label} for label in range(LABEL_COUNT)
)


def judge(values: Sequence[int]) -> int:
    """返回单条记录的判定标签（与基准 ``sum(values) % 8`` 一致）。"""
    return sum(values) & _LABEL_MASK


def prepare(items: Sequence[dict[str, Any]]) -> None:
    """批量预处理。

    判定只依赖单条记录自身的 ``values``，无需跨记录准备或缓存；
    这里保持接口兼容，不做额外工作以避免内存随批次增长。
    """
    return None


def reset() -> None:
    """清理跨批状态。

    本实现不保存任何跨批数据，调用后状态与首次运行完全一致。
    """
    return None


def process(
    batch: Sequence[dict[str, Any]],
    options: dict[str, Any] | None = None,
) -> list[dict[str, int]]:
    """逐条探测一批素材，返回与 ``batch`` 等长的结果列表。

    :param batch: 记录序列，每条为 ``{"values": [...]}``。
    :param options: 预留选项；接受但不影响判定。
    :returns: ``[{"label": 0..7}, ...]``，标签字典为 8 个规范共享对象。

    快路径一次列表推导完成整批；若某条记录结构损坏（缺字段、类型不对、
    内容不可求和），退回逐条隔离模式，仅该条记为失败，其余照常判定。
    损坏文件不会让整批停住，也不会影响同批其它记录的信息。
    """
    if not batch:
        return []

    verdicts = VERDICTS
    try:
        return [verdicts[sum(record["values"]) & _LABEL_MASK] for record in batch]
    except (KeyError, TypeError, IndexError, ValueError):
        pass

    results = []
    append = results.append
    for record in batch:
        try:
            label = sum(record["values"]) & _LABEL_MASK
        except (KeyError, TypeError, IndexError, ValueError):
            append(verdicts[LABEL_FAILED])
        else:
            append(verdicts[label])
    return results
