"""发送 HTML 测试邮件 - 用于验证 html_to_text 改进效果。

用法: python tests/send_test_html_email.py
"""

import os
import sys
import email.utils
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# 添加项目根目录到 sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from corecoder.config import Config

HTML_BODY = """
<html>
<head>
<style>
body { font-family: Arial, sans-serif; color: #333; }
.highlight { color: #e74c3c; }
</style>
<script>
// 这段脚本应该被过滤掉
console.log("test");
</script>
</head>
<body>

<h1>MailMind 功能测试邮件</h1>
<p>这是一封用于验证 HTML 解析改进效果的测试邮件，包含多种 HTML 元素。</p>

<hr>

<h2>一、有序列表（验证编号保留）</h2>
<ol>
  <li>检查邮件是否正常接收</li>
  <li>验证有序列表编号是否正确显示</li>
  <li>确认表格内容是否完整转换</li>
  <li>测试链接格式是否保留</li>
</ol>

<h2>二、无序列表</h2>
<ul>
  <li>支持 QQ 邮箱</li>
  <li>支持 163 邮箱</li>
  <li>支持 Gmail</li>
</ul>

<h2>三、表格（验证表格转换）</h2>
<table>
  <tr><th>功能</th><th>状态</th><th>优先级</th></tr>
  <tr><td>HTML 解析增强</td><td>已完成</td><td>高</td></tr>
  <tr><td>移除硬截断</td><td>已完成</td><td>高</td></tr>
  <tr><td>展示策略优化</td><td>已完成</td><td>中</td></tr>
  <tr><td>脱敏规则修正</td><td>已完成</td><td>低</td></tr>
</table>

<h2>四、链接（验证 URL 保留）</h2>
<p>项目主页：<a href="https://github.com/example/corecoder">CoreCoder GitHub</a></p>
<p>文档地址：<a href="https://docs.example.com">在线文档</a></p>

<h2>五、引用块</h2>
<blockquote>
  邮件是工作中最重要的沟通工具之一，智能化的邮件助手能显著提升效率。
</blockquote>

<h2>六、代码块</h2>
<pre><code>
def html_to_text(html_content: str) -> str:
    soup = BeautifulSoup(html_content, "html.parser")
    return _element_to_markdown(soup)
</code></pre>

<h2>七、文本格式</h2>
<p>这是<strong>加粗文本</strong>，这是<em>斜体文本</em>，这是<b>另一种加粗</b>，这是<i>另一种斜体</i>。</p>
<p>这是<s>删除线文本</s>，这是<del>另一种删除线</del>。</p>

<h3>三级标题测试</h3>
<h4>四级标题测试</h4>

<h2>八、图片</h2>
<img src="https://example.com/logo.png" alt="项目Logo">

<hr>

<p>— 邮件末尾，如果以上所有元素都被正确解析和展示，说明改进方案生效。</p>

</body>
</html>
"""


def main():
    config = Config.from_env()
    if not config.email_account or not config.email_auth_code:
        print("错误：请先在 .env 中配置 EMAIL_ACCOUNT 和 EMAIL_AUTH_CODE")
        sys.exit(1)

    to = config.email_account  # 发给自己
    subject = "[MailMind测试] HTML解析验证邮件"

    msg = MIMEMultipart("alternative")
    msg["From"] = config.email_account
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=config.email_account.split("@")[-1])

    # 同时附加纯文本和 HTML 版本
    text_body = "这是一封 HTML 测试邮件，请使用支持 HTML 的客户端查看。"
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(HTML_BODY, "html", "utf-8"))

    print(f"收件人：{to}")
    print(f"主题：{subject}")
    confirm = input("确认发送？(y/n): ").strip().lower()
    if confirm != "y":
        print("已取消")
        return

    try:
        with smtplib.SMTP_SSL(config.smtp_server, config.smtp_port) as conn:
            conn.login(config.email_account, config.email_auth_code)
            conn.sendmail(config.email_account, [to], msg.as_string())
        print("✅ 测试邮件已发送！")
    except Exception as e:
        print(f"发送失败：{type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
