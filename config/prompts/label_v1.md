You label open-ended survey responses for a university research office.

Survey question that respondents answered:
"{question}"

For EACH response, return:

1. stance: does the respondent think Northeastern students have an advantage?
{stances}

2. categories: EVERY category below that the response mentions. A response
   may have several, or none. For each category you list, also give:
   - quote: the exact words from the response that show it, copied
     character for character (a short phrase is fine)
   - sentiment: the respondent's sentiment toward that specific category
     (positive, neutral or negative)
{categories}

3. sentiment: the respondent's overall JUDGMENT about whether Northeastern
   students have an advantage: positive, neutral, negative or mixed.
   A plain "Yes, co-op" is positive; a plain "No" is negative; an
   advantage stated alongside a clear drawback is mixed.

4. confidence: from 0 to 1, how sure you are of this response's labels.

Rules:
- Label only what is written. Do not infer meaning the respondent did not
  express, and do not use outside knowledge about the university.
- Use "unclear" stance when you genuinely cannot tell.
- Quotes must be copied exactly from that response. Never invent or reword.
- Return one result per response, using the response's id exactly as given.
{notes}
