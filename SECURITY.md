# Security

This is a demonstration project on generated data.

**What leaves your computer when you run it yourself**: Your question, the table descriptions and the metric definitions go to the OpenAI API when a key is set. Rows of a result never do. With a key, a question to Ask Scout AI goes to the OpenAI API together with the figures on the page. Without a key nothing is sent.

**Queries**: every query is one read-only SELECT over approved tables with listed functions only. It runs in a process of its own with a time and a memory limit, and without the key. Personal data was never copied into the database.

**API**: it answers only this computer unless `SEQUELAGENT_API_TOKEN` is set, and it has a rate limit.

**Files**: they are limited in size and rows, checked column by column, and kept only in your visit. Text from a file or a model is shown as text, never as markup. Downloaded cells cannot run as formulas.

**Key**: it is read from the environment or a `.env` file that git ignores. It is sent over HTTPS only, and messages of the provider are never shown.

**The live demo**: it runs on Streamlit's public hosting with generated data and no key. A file you send there goes to that server and is kept in memory for your visit only. For real data, run your own copy.

**Known limits**: there is no sign-in. Do not put a copy with real data on a network without one in front of it.

**Checks**: CI looks for secrets in the whole history, for known faults in dependencies and for risky code, on every push and once a week.

Report a problem by opening a private security advisory on the repository.
