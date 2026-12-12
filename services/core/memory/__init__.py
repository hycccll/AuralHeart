"""memory 包：SQLite 层（``memory.db``）与记忆存储（``memory.store``）。

子模块直接导入（``from memory.store import MemoryStore``）；包级不做 re-export，
避免维护一份没有调用方的重复导出面。
"""
