"""与具体业务域无关的横切基础设施：字节解码（`encoding.py`）、日志配置
（`logging_setup.py`）、网络瞬时错误重试（`net_retry.py`）。

和 `config.py`/`prompts.py` 不同——那两个是包根下的全局一等公民模块，这里
是可以被任意子包依赖、但本身不含业务逻辑的基础工具。
"""
