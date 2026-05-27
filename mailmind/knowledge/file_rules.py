"""File domain rules - injected when a file tool is first called."""

FILE_RULES = """\
## 文件操作
- **先读后改。** 修改文件前务必先读取它。
- **小改动用 edit_file。** 定向修改用 edit_file；只有新建文件或完全重写时才用 write_file。
- **edit_file 唯一性。** 使用 edit_file 时，old_string 要包含足够上下文确保唯一匹配。
"""
