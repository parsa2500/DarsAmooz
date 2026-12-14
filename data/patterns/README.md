# الگوهای آزمون (پایگاه دانش ایستا)

این پوشه دانش طراحی تست را نگه می‌دارد که در ۲۳ آذر ۱۴۰۵ (۱۴ دسامبر ۲۰۲۶) با جست‌وجوی وب جمع شد.
متن الگوها خلاصه و بازنویسیِ خود ماست. هیچ سؤال واقعی کنکور یا کتاب در این فایل‌ها کپی نشده است.
منبع هر فایل در `sources` آمده است.

در زمان اجرا هیچ جست‌وجوی وبی انجام نمی‌شود و ایجنت‌های یابنده خاموش می‌مانند.

| فایل | سبک | تعداد الگو |
| --- | --- | --- |
| konkur.json | کنکور سراسری (همهٔ درس‌ها، دام‌های تستی) | 13 |
| physics.json | فیزیک (کنکور، نهایی، عمومی) | 8 |
| nahayi.json | امتحان نهایی / مدرسه | 7 |
| general_mcq.json | اصول هالادینا و سطوح بلوم (قواعدش پایهٔ همهٔ سبک‌هاست) | 6 |
| cefr_english.json | زبان انگلیسی (CEFR / IELTS / کنکور زبان) | 12 |

## ساختار

```json
{
  "id": "konkur", "title_fa": "...", "exam_styles": ["konkur"], "languages": ["fa"], "subjects": ["*"],
  "sources": [{"id": "darsbama", "title": "...", "url": "https://...", "accessed": "2026-12-14", "note_fa": "..."}],
  "style_rules": ["English instruction for the model ..."],
  "patterns": [{
    "id": "konkur.intermediate_answer", "name_fa": "جواب مرحلهٔ میانی",
    "question_type": "trap", "cognitive_level": "apply", "difficulty": "hard",
    "instruction": "...", "distractor_tips": ["..."], "sources": ["darsbama"],
    "needs_numbers": true, "allows_negative": false, "keep_option_order": false
  }]
}
```

- `question_type` یکی از این‌هاست: concept، calculation، trap، application، inference، comparison، vocabulary، grammar، reading.
- `needs_numbers`: فقط وقتی متن عدد داشته باشد انتخاب می‌شود.
- `allows_negative`: الگوی «نادرست است». در هر درخواست حداکثر یکی از این الگوها می‌آید.
- `keep_option_order`: گزینه‌ها جابه‌جا نمی‌شوند، مثلاً در الگوی شمارشی «۱، ۲، ۳، ۴».

برای افزودن الگو، یک شیء به `patterns` اضافه کنید و منبعش را در `sources` بگذارید.
بعد `darsamooz patterns` و تست‌ها را اجرا کنید.
