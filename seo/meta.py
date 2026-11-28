import json

def build_json_ld(article, date_str):
    return {
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "headline": article.title,
        "description": article.meta_description,
        "datePublished": f"{date_str}T08:00:00Z",
        "author": {"@type": "Organization", "name": "TCGnify"},
        "publisher": {"@type": "Organization", "name": "TCGnify"},
        "mainEntityOfPage": {"@type": "WebPage", "@id": f"https://tcgnify.blogspot.com/{article.slug}"},
    }

def inject_json_ld(html_content, article, date_str):
    schema = json.dumps(build_json_ld(article, date_str), ensure_ascii=False)
    return html_content + f'\n<script type="application/ld+json">{schema}</script>'
