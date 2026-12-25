"""双引擎建表语句与 UPSERT 片段。

SQLite 与 MySQL 的 DDL、冲突更新语法不同，集中放在这里，
由 db.engine 按 DATABASE_URL 选择，避免散落在业务代码中。
"""

SQLITE_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS articles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL,
        title TEXT NOT NULL,
        summary TEXT NOT NULL,
        content TEXT NOT NULL,
        tags TEXT NOT NULL DEFAULT '[]',
        `date` TEXT NOT NULL,
        read_time TEXT NOT NULL DEFAULT '1 分钟',
        is_custom INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS favorites (
        article_id INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (article_id) REFERENCES articles (id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS stocks (
        code TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        market TEXT NOT NULL,
        is_us INTEGER NOT NULL DEFAULT 0,
        is_index INTEGER NOT NULL DEFAULT 0,
        group_name TEXT NOT NULL,
        sort_order INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS stock_quotes (
        code TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        price REAL,
        change_amount REAL,
        change_pct REAL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS stock_klines (
        code TEXT NOT NULL,
        trade_date TEXT NOT NULL,
        open REAL NOT NULL,
        high REAL NOT NULL,
        low REAL NOT NULL,
        close REAL NOT NULL,
        volume REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (code, trade_date)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kline_sync (
        code TEXT PRIMARY KEY,
        source TEXT NOT NULL,
        fetched_at TEXT NOT NULL
    )
    """,
]

MYSQL_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS articles (
        id INT AUTO_INCREMENT PRIMARY KEY,
        category VARCHAR(20) NOT NULL,
        title VARCHAR(200) NOT NULL,
        summary VARCHAR(500) NOT NULL,
        content MEDIUMTEXT NOT NULL,
        tags VARCHAR(500) NOT NULL DEFAULT '[]',
        `date` CHAR(10) NOT NULL,
        read_time VARCHAR(20) NOT NULL DEFAULT '1 分钟',
        is_custom TINYINT NOT NULL DEFAULT 0
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS favorites (
        article_id INT PRIMARY KEY,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT fk_favorites_article FOREIGN KEY (article_id)
            REFERENCES articles (id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS stocks (
        code VARCHAR(20) PRIMARY KEY,
        name VARCHAR(50) NOT NULL,
        market VARCHAR(30) NOT NULL,
        is_us TINYINT NOT NULL DEFAULT 0,
        is_index TINYINT NOT NULL DEFAULT 0,
        group_name VARCHAR(30) NOT NULL,
        sort_order INT NOT NULL DEFAULT 0
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS stock_quotes (
        code VARCHAR(20) PRIMARY KEY,
        name VARCHAR(50) NOT NULL,
        price DOUBLE,
        change_amount DOUBLE,
        change_pct DOUBLE,
        updated_at DATETIME NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS stock_klines (
        code VARCHAR(20) NOT NULL,
        trade_date CHAR(10) NOT NULL,
        open DOUBLE NOT NULL,
        high DOUBLE NOT NULL,
        low DOUBLE NOT NULL,
        close DOUBLE NOT NULL,
        volume DOUBLE NOT NULL DEFAULT 0,
        PRIMARY KEY (code, trade_date)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS kline_sync (
        code VARCHAR(20) PRIMARY KEY,
        source VARCHAR(20) NOT NULL,
        fetched_at DATETIME NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
]

SQLITE_KLINE_UPSERT = """
    INSERT INTO stock_klines (code, trade_date, open, high, low, close, volume)
    VALUES (?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(code, trade_date) DO UPDATE SET
        open = excluded.open, high = excluded.high, low = excluded.low,
        close = excluded.close, volume = excluded.volume
"""
MYSQL_KLINE_UPSERT = """
    INSERT INTO stock_klines (code, trade_date, open, high, low, close, volume)
    VALUES (?, ?, ?, ?, ?, ?, ?)
    ON DUPLICATE KEY UPDATE
        open = VALUES(open), high = VALUES(high), low = VALUES(low),
        close = VALUES(close), volume = VALUES(volume)
"""
SQLITE_QUOTE_UPSERT = """
    INSERT INTO stock_quotes (code, name, price, change_amount, change_pct, updated_at)
    VALUES (?, ?, ?, ?, ?, ?)
    ON CONFLICT(code) DO UPDATE SET
        name = excluded.name, price = excluded.price, change_amount = excluded.change_amount,
        change_pct = excluded.change_pct, updated_at = excluded.updated_at
"""
MYSQL_QUOTE_UPSERT = """
    INSERT INTO stock_quotes (code, name, price, change_amount, change_pct, updated_at)
    VALUES (?, ?, ?, ?, ?, ?)
    ON DUPLICATE KEY UPDATE
        name = VALUES(name), price = VALUES(price), change_amount = VALUES(change_amount),
        change_pct = VALUES(change_pct), updated_at = VALUES(updated_at)
"""
SQLITE_SYNC_UPSERT = """
    INSERT INTO kline_sync (code, source, fetched_at) VALUES (?, ?, ?)
    ON CONFLICT(code) DO UPDATE SET source = excluded.source, fetched_at = excluded.fetched_at
"""
MYSQL_SYNC_UPSERT = """
    INSERT INTO kline_sync (code, source, fetched_at) VALUES (?, ?, ?)
    ON DUPLICATE KEY UPDATE source = VALUES(source), fetched_at = VALUES(fetched_at)
"""
