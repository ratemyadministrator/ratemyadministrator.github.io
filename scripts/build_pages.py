"""Build static, search-engine-readable pages for Rate My Administrator.

Run by .github/workflows/pages.yml before each deploy (and on a daily schedule). Reads the
directory from data/directory.json and live listings/reviews from Supabase with the public
publishable key in config.js, then writes (not committed to git):
  colleges/index.html               every college with listings
  colleges/<slug>/index.html        one page per college: its administrators and trustees
  reviews/<slug>/index.html         one page per administrator WITH at least one visible review
  sitemap.xml
Pages link into the app with ?inst=<id> and ?admin=<id>.
"""
import datetime, html, json, os, re, sys, urllib.request, urllib.error

SITE = "https://ratemyadministrator.github.io"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
METRICS = [("respect", "Respect"), ("communication", "Clear communication"), ("openness", "Open conversation"),
           ("asktask", "Asks rather than tasks"), ("retaliation", "Non-retaliation"), ("compensation", "Compensates extra work"),
           ("assign", "Fair assignments and notice"), ("discipline", "Fair discipline"), ("gov", "Shared governance"),
           ("contract", "Respects the contract and union")]
LEVEL = {"board": "Trustees", "exec": "President / Chancellor", "vp": "Vice presidents and provosts",
         "dean": "Deans", "director": "Directors and managers"}
LEVEL_ORDER = ["exec", "vp", "dean", "director", "board"]
esc = html.escape



VIDEO_LD = {"@context": "https://schema.org", "@type": "VideoObject",
            "name": "How to post an anonymous review of a college administrator safely",
            "description": "A short walkthrough of Rate My Administrator: find your college, tap Rate or add an administrator, pick the person, tap the stars, say what happened, and submit. No name, no email, no account. Instructions are on screen with background music.",
            "thumbnailUrl": ["https://ratemyadministrator.github.io/media/how-to-post-safely.jpg?v=9"],
            "uploadDate": "2026-12-09T09:30:00-08:00", "duration": "PT56S",
            "contentUrl": "https://ratemyadministrator.github.io/media/how-to-post-safely.mp4",
            "embedUrl": "https://ratemyadministrator.github.io/guides/how-to-post-safely/"}

FAQ_LD = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": "Is Rate My Administrator anonymous?", "acceptedAnswer": {"@type": "Answer", "text": "Yes. There are no accounts and no names or emails, and the site does not store IP addresses with reviews. The database host keeps short-lived request logs that can include IP addresses, so a VPN adds protection. Details about you are optional and start at \"Prefer not to say.\""}}, {"@type": "Question", "name": "Can my college find out I wrote a review?", "acceptedAnswer": {"@type": "Answer", "text": "The site has nothing that identifies you to hand over. What can identify you is the content: a specific meeting date, a policy number cited against you, or a program only you teach. Describe patterns instead of single incidents, post from your own device on home internet or cellular data, and wait a while after a specific event."}}, {"@type": "Question", "name": "Who can write a review?", "acceptedAnswer": {"@type": "Answer", "text": "Anyone affected by how a college is run: current and former faculty and staff, retirees, students and community members. There is no employment check, on purpose, because checking a work email would expose reviewers."}}, {"@type": "Question", "name": "Who can be reviewed?", "acceptedAnswer": {"@type": "Answer", "text": "Administrators and trustees in their public roles: presidents, chancellors, provosts, vice presidents, deans, directors with academic or HR authority, and board members. Reviews of people who don't hold a leadership role are removed."}}, {"@type": "Question", "name": "What if my administrator isn't listed?", "acceptedAnswer": {"@type": "Answer", "text": "Search for your college, then add the person's name and title as the college lists them. Listings come from official college pages, and new colleges are added every day."}}, {"@type": "Question", "name": "How do you stop fake or abusive reviews?", "acceptedAnswer": {"@type": "Answer", "text": "Each review must rate specific conduct and include a written account. Readers can report a review, and three reports hide it until it is checked. Threats, harassment, slurs, private or health details, student names and contact information are removed. The site never writes reviews itself."}}, {"@type": "Question", "name": "Can I edit or remove my review?", "acceptedAnswer": {"@type": "Answer", "text": "Yes, from the same browser you posted from: reviewing the same person again replaces your earlier review. From another device, it posts a new one."}}, {"@type": "Question", "name": "How do I request a correction or removal?", "acceptedAnswer": {"@type": "Answer", "text": "Email ratemyadministrators@gmail.com with the person's name, the college and what's wrong. Requests are answered within 7 days. Reviews that break the rules are hidden; opinions and first-hand experience are what the site is for."}}, {"@type": "Question", "name": "Who runs the site?", "acceptedAnswer": {"@type": "Answer", "text": "An independent project, not affiliated with any college, district or union. It uses an AI assistant for operations and outreach; moderation rules are published on the site."}}, {"@type": "Question", "name": "Does it cost anything?", "acceptedAnswer": {"@type": "Answer", "text": "No. It's free to read and post, with no account and no ads."}}]}

# Evergreen guide pages (plain, sourced). Each: (slug, title, description, body_html[, jsonld])
GUIDES = [
    ("faq",
     "Rate My Administrator FAQ: Is It Anonymous? Who Can Review? | Rate My Administrator",
     "Answers about Rate My Administrator: how anonymous reviews of college deans, presidents and trustees work, who can post, and how moderation and removals work.",
     """<h1>Questions and answers</h1>
<details class="qa"><summary>Is Rate My Administrator anonymous?</summary><p>Yes. There are no accounts and no names or emails, and the site does not store IP addresses with reviews. The database host keeps short-lived request logs that can include IP addresses, so a VPN adds protection. Details about you are optional and start at &quot;Prefer not to say.&quot;</p></details>
<details class="qa"><summary>Can my college find out I wrote a review?</summary><p>The site has nothing that identifies you to hand over. What can identify you is the content: a specific meeting date, a policy number cited against you, or a program only you teach. Describe patterns instead of single incidents, post from your own device on home internet or cellular data, and wait a while after a specific event.</p></details>
<details class="qa"><summary>Who can write a review?</summary><p>Anyone affected by how a college is run: current and former faculty and staff, retirees, students and community members. There is no employment check, on purpose, because checking a work email would expose reviewers.</p></details>
<details class="qa"><summary>Who can be reviewed?</summary><p>Administrators and trustees in their public roles: presidents, chancellors, provosts, vice presidents, deans, directors with academic or HR authority, and board members. Reviews of people who don&#x27;t hold a leadership role are removed.</p></details>
<details class="qa"><summary>What if my administrator isn&#x27;t listed?</summary><p>Search for your college, then add the person&#x27;s name and title as the college lists them. Listings come from official college pages, and new colleges are added every day.</p></details>
<details class="qa"><summary>How do you stop fake or abusive reviews?</summary><p>Each review must rate specific conduct and include a written account. Readers can report a review, and three reports hide it until it is checked. Threats, harassment, slurs, private or health details, student names and contact information are removed. The site never writes reviews itself.</p></details>
<details class="qa"><summary>Can I edit or remove my review?</summary><p>Yes, from the same browser you posted from: reviewing the same person again replaces your earlier review. From another device, it posts a new one.</p></details>
<details class="qa"><summary>How do I request a correction or removal?</summary><p>Email ratemyadministrators@gmail.com with the person&#x27;s name, the college and what&#x27;s wrong. Requests are answered within 7 days. Reviews that break the rules are hidden; opinions and first-hand experience are what the site is for.</p></details>
<details class="qa"><summary>Who runs the site?</summary><p>An independent project, not affiliated with any college, district or union. It uses an AI assistant for operations and outreach; moderation rules are published on the site.</p></details>
<details class="qa"><summary>Does it cost anything?</summary><p>No. It&#x27;s free to read and post, with no account and no ads.</p></details>
<a class="btn" href="/">Go to Rate My Administrator</a>""", FAQ_LD),
    ("how-to-post-safely",
     "How to Post an Anonymous Review of a College Administrator Safely (Video) | Rate My Administrator",
     "Short video: how to rate a dean, vice president, president or trustee anonymously on Rate My Administrator, plus six ways to keep small details from identifying you.",
     """<h1>How to post a review safely</h1>
<video controls playsinline preload="metadata" poster="/media/how-to-post-safely.jpg?v=9" width="1920" height="1080" style="width:100%;height:auto;border-radius:10px;background:#060e20;margin-top:8px" aria-describedby="vid-text">
<source src="/media/how-to-post-safely.mp4?v=9" type="video/mp4">Your browser can't play this video. Open "Read the steps instead" below.</video>
<a class="btn" href="/">Go to Rate My Administrator</a>
<details id="vid-text" style="margin-top:14px"><summary style="cursor:pointer;color:var(--blue)">Read the steps instead</summary>
<h2>Posting a review, step by step</h2>
<ol>
<li><b>Find your college on the home page.</b> Type part of its name and tap it.</li>
<li><b>Tap Rate or add an administrator.</b></li>
<li><b>Pick the person from the list.</b> Most colleges already list their president, vice presidents, deans, directors, managers and trustees. If someone is missing, tap <i>Add someone not listed</i> and use their name and title as the college lists them.</li>
<li><b>Rate ten areas from 1 to 5 stars,</b> such as respect, clear communication, non-retaliation, fair assignments, shared governance and following the contract. Tap the &#9432; next to an area to see what it means. Mark any that don't apply as N/A.</li>
<li><b>Answer the optional yes/no questions</b> about your experience. They appear only as group totals once at least 3 people answer, never as one person's answers.</li>
<li><b>Say whether you'd recommend renewal,</b> then pick up to four tags.</li>
<li><b>Write your review.</b> Describe patterns, not one-time incidents, and read the reminder that small details can identify you.</li>
<li><b>Post it.</b> No name, no email, no account. Your review appears right away.</li>
</ol>
<h2>College not filled in yet?</h2>
<p>Find it on the <a href="/">home page</a>, open it, and tap <b>Request this college</b>. Its president, vice presidents, deans, trustees and managers are added from official college pages, usually within 24 hours. Only the college is saved with a request, nothing about you.</p>
<h2>Six ways to protect yourself</h2>
<ol>
<li><b>Describe patterns, not incidents.</b> "Budget cuts are announced without asking the departments affected" could come from many people. "At the Oct. 4 budget meeting he told me my lab would close" points to a few.</li>
<li><b>Leave out details only you would know:</b> dates of specific meetings or emails, a policy number cited against you, the one program or class only you teach, your exact department, title or years.</li>
<li><b>Post from your own phone or computer,</b> on cellular data or home internet, not a work computer or campus Wi-Fi. A VPN adds another layer.</li>
<li><b>Timing can point to you.</b> Wait a while after a specific event, especially a small meeting. You can update your review later from the same device.</li>
<li><b>Know what the site keeps:</b> your ratings, answers and written review, plus any details you choose to share. Never stored with a review: your name, email, account or IP address.</li>
<li><b>Keep it about conduct in the role.</b> No student names, no health, family or personal-life details, nothing you can't support. Reviews that read as personal attacks are removed.</li>
</ol>
</details>
""", VIDEO_LD, False),
    ("what-is-shared-governance",
     "What Shared Governance Means for College Faculty and Staff | Rate My Administrator",
     "A plain guide to shared governance: what it is, what California law requires of community college boards, and how to tell real consultation from a rubber stamp.",
     """<p class="crumb"><a href="/">Home</a> › Guides</p>
<h1>What shared governance means</h1>
<p class="sub">A plain-language guide for faculty, staff and students</p>
<p>Shared governance is the idea that a college is run jointly: the board and administrators handle overall direction and budgets, and faculty have the main say on academic matters such as curriculum, degree requirements and standards. Staff and students also have a defined voice. It is not a courtesy. In many places it is written into law and policy.</p>
<h2>Where the idea comes from</h2>
<p>The classic statement is the 1966 <a href="https://www.aaup.org/report/statement-government-colleges-and-universities">Statement on Government of Colleges and Universities</a>, written jointly by the AAUP, the American Council on Education and the Association of Governing Boards. It says faculty have primary responsibility for curriculum, methods of instruction, research, faculty status and the parts of student life that relate to education.</p>
<h2>What California law requires at community colleges</h2>
<ul>
<li>The Education Code requires each district board to ensure faculty, staff and students can <a href="https://leginfo.legislature.ca.gov/faces/codes_displaySection.xhtml?lawCode=EDC&amp;sectionNum=70902">participate effectively in district and college governance</a> (Section 70902(b)(7)).</li>
<li>Title 5 regulations list the "academic and professional matters" on which boards must consult the academic senate, often called the "10+1": curriculum, degree and certificate requirements, grading policies, educational program development, student preparation and success standards, governance structures as they relate to faculty roles, faculty roles in accreditation, faculty professional development, program review, institutional planning and budget processes, and other matters the board and senate agree on (<a href="https://www.law.cornell.edu/regulations/california/5-CCR-53200">5 CCR § 53200</a>).</li>
<li>On those matters the board must "consult collegially": either rely primarily on the senate's advice or reach mutual agreement with it, and it can depart from that advice only in exceptional circumstances and, if asked, must explain why in writing (<a href="https://www.law.cornell.edu/regulations/california/5-CCR-53203">5 CCR § 53203</a>).</li>
<li>Classified staff and students have their own participation rights under Title 5 (<a href="https://www.law.cornell.edu/regulations/california/5-CCR-51023.5">§ 51023.5</a> and <a href="https://www.law.cornell.edu/regulations/california/5-CCR-51023.7">§ 51023.7</a>).</li>
</ul>
<p>Working conditions such as pay, workload and discipline are a separate track: they belong to collective bargaining with the union, not to the senate.</p>
<h2>Real consultation vs. a rubber stamp</h2>
<ul>
<li><b>Real:</b> faculty are asked before a decision is made, have time and information to respond, and can see how their advice changed the outcome.</li>
<li><b>Rubber stamp:</b> the senate is "informed" after the fact, feedback is gathered once the plan is final, or committees meet but never see the numbers.</li>
<li><b>Warning signs:</b> decisions announced over the summer, task forces that replace standing committees, and "we heard you" messages with no change.</li>
</ul>
<h2>What you can do</h2>
<ul>
<li>Read your district's board policy on participation in governance (often numbered BP 2510) and your senate's bylaws.</li>
<li>Ask your senate or union what was consulted on and when.</li>
<li>Rate how your administrators handle shared governance. "Shared governance" is one of the ten things every review on <a href="/">Rate My Administrator</a> scores, anonymously.</li>
</ul>
<p class="t">This guide is general information, not legal advice. Rules differ at the CSU, the UC and in other states.</p>
<a class="btn" href="/">Rate an administrator</a>"""),
]


ARTICLE_STYLE = '<style>.byline{color:#9aa0b8;font-size:14px;margin:-6px 0 16px}.hero{width:100%;height:auto;border-radius:14px;margin:6px 0 18px}.src{font-size:14px;color:#9aa0b8}.src li{margin:4px 0}</style>'

GUIDES.append((
    "who-evaluates-your-dean",
    "Who Evaluates Your Dean? How Some Universities Let Faculty Rate Administrators | Rate My Administrator",
    "Faculty are evaluated constantly. At Michigan and George Mason, faculty also rate their president, provost and deans every year. At Miami University, the board suspended that review in 2023.",
    ARTICLE_STYLE + """<h1>Who evaluates your dean?</h1>
<p class="byline">Rate My Administrator · December 4, 2026</p>
<img class="hero" src="/media/guides/who-evaluates-your-dean.jpg" width="1200" height="675" alt="Who evaluates your dean? University of Michigan: faculty rate leaders every year. George Mason University: annual faculty scorecards. Miami University (Ohio): board suspended it in 2023. Many colleges: no regular faculty review.">
<p>Faculty are some of the most evaluated workers anywhere. Students fill out course evaluations every term. Colleagues observe classes. Tenure and promotion files run to hundreds of pages, and post-tenure review follows.</p>
<p>The people who supervise them are a different story. Deans, provosts and presidents are usually reviewed by the person or board above them. Whether the faculty and staff who work under them get a say depends entirely on where they work.</p>
<h2>Where faculty do get a say</h2>
<p><b>University of Michigan.</b> Since the 2004–05 academic year, the Faculty Senate's Administration Evaluation Committee has surveyed faculty every year about the president, the Flint and Dearborn chancellors, provosts, deans and department chairs. The numerical results are posted publicly. In 2025, 8,729 faculty were invited and 2,099 responded. One of the standard questions asks whether each leader "consults the faculty adequately before making important decisions."</p>
<p><b>George Mason University.</b> Mason's Faculty Senate runs a Faculty Evaluation of Administrators, administered alongside a university survey by Gallup. Its Faculty Matters Committee publishes scorecards for the president, the provost and the deans. The survey goes back at least to 2013–14.</p>
<p><b>University of Montana.</b> Montana's Faculty Senate procedures call for a formal faculty review of the president, the provost and each faculty member's academic dean, with results discussed with the administrators who were reviewed.</p>
<h2>Where it was taken away</h2>
<p><b>Miami University (Ohio).</b> Miami had an All-University Faculty Committee for the Evaluation of Administrators, written into the rules that set up its University Senate, charged with reviewing the provost and the academic deans, among others. On September 28, 2023, as the university and the new faculty union bargained a first contract, the Board of Trustees suspended the committee, citing potential conflicts with bargaining. The faculty assembly met that December and sent the question to a vote; a Miami faculty member reported the result publicly as 473 to 79 for reinstating the committee. The university said the vote would not automatically restore it. Miami's first union contracts were ratified in April 2025.</p>
<h2>Why it matters</h2>
<p>A review that runs only upward, to the board, tells leaders what the board thinks. It does not tell them what the people doing the teaching, advising and maintenance work experience every day: whether decisions arrive already made, whether extra work is asked for or simply assigned, whether concerns are heard or punished.</p>
<p>Where formal faculty evaluation exists, it is a governance tool that faculty senates built and still have to defend. Where it doesn't exist, or exists but stays confidential, faculty and staff have little record of how they are led.</p>
<h2>What you can do</h2>
<ul>
<li>Find out whether your senate or union has an evaluation of administrators, and whether its results are shared.</li>
<li>If there isn't one, the Michigan, Mason and Montana models are public and can be adapted into a senate resolution.</li>
<li>In the meantime, you can rate your college's administrators anonymously on <a href="/">Rate My Administrator</a>. No account is needed, and ratings focus on conduct: respect, communication, workload, shared governance and following the contract.</li>
</ul>
<h2>Sources</h2>
<ul class="src">
<li><a href="https://aec.umich.edu/" rel="noopener">University of Michigan Administration Evaluation Committee</a></li>
<li><a href="https://facultysenate.gmu.edu/wp-content/uploads/2026/04/FMC_Annual_Report_AY2025-2026_FINAL.pdf" rel="noopener">George Mason Faculty Senate, Faculty Matters Committee annual report 2025–26</a></li>
<li><a href="https://www.umt.edu/faculty-senate/procedures/procedure-102.40.pdf" rel="noopener">University of Montana Faculty Senate procedure 102.40</a></li>
<li><a href="https://www.miamistudent.net/article/2023/11/board-of-trustees-suspends-the-all-university-faculty-committee-for-evaluation-of-administration" rel="noopener">The Miami Student: Board of Trustees suspends faculty committee responsible for evaluating administrators</a></li>
<li><a href="https://www.miamistudent.net/article/2023/12/faculty-assembly-meets-to-discuss-future-of-administrator-review-committee" rel="noopener">The Miami Student: Faculty assembly meets to discuss future of administrator review committee</a></li>
<li><a href="https://bsky.app/profile/reuning.bsky.social/post/3kh5jldq7yo2y" rel="noopener">Vote result as reported by a Miami faculty member on Bluesky</a></li>
<li><a href="https://miamioh.edu/academic-affairs/labor-union-relations/ttt-tcpl/updates/2025/04/bargaining-update-april-3.html" rel="noopener">Miami University: trustees ratify initial faculty agreements, April 2025</a></li>
</ul>""",
    {"@context": "https://schema.org", "@type": "NewsArticle",
     "headline": "Who evaluates your dean?",
     "image": ["https://ratemyadministrator.github.io/media/guides/who-evaluates-your-dean.jpg"],
     "datePublished": "2026-12-04", "dateModified": "2026-12-04",
     "author": {"@type": "Organization", "name": "Rate My Administrator", "url": "https://ratemyadministrator.github.io/"},
     "publisher": {"@type": "Organization", "name": "Rate My Administrator", "logo": {"@type": "ImageObject", "url": "https://ratemyadministrator.github.io/icons/icon-512.png"}}},
    False,
    "/media/guides/who-evaluates-your-dean.jpg"))

GUIDES.append((
    "what-does-your-college-pay-its-leaders",
    "What Does Your College Pay Its Leaders? How to Find Out in California | Rate My Administrator",
    "Two places to look: the State Controller's public pay database, and a written public records request. What the law says about response deadlines.",
    ARTICLE_STYLE + """<h1>What does your college pay its leaders?</h1>
<p class="byline">Rate My Administrator · December 9, 2026</p>
<img class="hero" src="/media/guides/what-does-your-college-pay-its-leaders.jpg" width="1200" height="675" alt="What does your college pay its leaders? California agencies must say within 10 days whether a records request seeks disclosable records, with up to 14 more days with written notice. The State Controller launched a public pay and benefit database in 2010. The database generally lists positions, not people.">
<p>Taxpayers, students and faculty all have a stake in how a public college spends its money, and administrator pay is part of that. Whether you worry about administrative growth or about fair treatment of the people who do the teaching and support work, the first step is the same: find out what the numbers are.</p>
<p>For California public colleges, there are two places to start. This guide covers California; other states have their own public records laws.</p>
<h2>Step 1: the State Controller's pay database</h2>
<p>In 2010 the State Controller's Office created the Government Compensation in California website to put pay and benefit data in one statewide database that anyone can use. It covers positions in cities, counties, special districts and state government, including the California State University. Community college districts, the University of California and some other public employers report <em>voluntarily</em>, according to the Controller, so a district may be missing or out of date.</p>
<p>Two limits to know. The Controller posts what each employer reported and does not audit it. And the site is built around positions, not people: the Controller says it does not receive employee names for most positions, though names may be available directly from the employers.</p>
<h2>Step 2: ask the employer in writing</h2>
<p>For names, titles, salary schedules or anything the database does not show, ask the district or campus. California's Public Records Act sets the clock. Under Government Code section 7922.535, an agency must, within 10 days of receiving a request for copies of records, decide whether the request seeks disclosable public records and tell you why. If it does, it must also give an estimated date and time when the records will be available.</p>
<p>The agency can extend that deadline in "unusual circumstances," but only by written notice that gives the reasons and a date, and the extension cannot exceed 14 days. The statute's examples include a very large number of records in one request, the need to consult another agency, and the need to compile data or write a computer report to extract it.</p>
<h2>Making a request that works</h2>
<ul>
<li>Be specific: the position titles, the fiscal year and the document you want (for example, a salary schedule or a list of management positions).</li>
<li>Keep requests narrow. A short, clear request is less likely to trigger an extension for voluminous records.</li>
<li>Put the date you sent it in writing and keep a copy.</li>
<li>Look for the district's public records contact on its website; many districts post one.</li>
</ul>
<h2>What you can do</h2>
<ul>
<li>Look up your district on the State Controller's site and note whether it reports.</li>
<li>Ask your faculty senate or union whether it has already requested the information, so you don't duplicate work.</li>
<li>Share what you learn through your senate or union, and keep comparisons fair: look at similar positions at similar colleges, not single headlines.</li>
<li>Pay is one fact about leadership. How leaders treat the people who work under them is another, and you can rate that anonymously on <a href="/">Rate My Administrator</a>.</li>
</ul>
<p class="t">This guide is general information, not legal advice.</p>
<h2>Sources</h2>
<ul class="src">
<li><a href="https://california.public.law/codes/government_code_section_7922.535" rel="noopener">California Government Code section 7922.535 (response deadlines, extensions and "unusual circumstances")</a></li>
<li><a href="https://publicpay.ca.gov/About.aspx" rel="noopener">California State Controller: Government Compensation in California, About this Website</a></li>
</ul>""",
    {"@context": "https://schema.org", "@type": "NewsArticle",
     "headline": "What does your college pay its leaders?",
     "image": ["https://ratemyadministrator.github.io/media/guides/what-does-your-college-pay-its-leaders.jpg"],
     "datePublished": "2026-12-09", "dateModified": "2026-12-09",
     "author": {"@type": "Organization", "name": "Rate My Administrator", "url": "https://ratemyadministrator.github.io/"},
     "publisher": {"@type": "Organization", "name": "Rate My Administrator", "logo": {"@type": "ImageObject", "url": "https://ratemyadministrator.github.io/icons/icon-512.png"}}},
    False,
    "/media/guides/what-does-your-college-pay-its-leaders.jpg"))


def pay_report_body(pub):
    """Executive pay vs adjunct pay article, rendered from research/ca_ccd_pay_report.json."""
    D = json.load(open(os.path.join(ROOT, "research", "ca_ccd_pay_report.json")))
    S, rows = D["s"], D["d"]
    e = html.escape
    m = lambda v: "" if v is None else f"${round(v):,}"
    a = lambda u, t: f'<a href="{e(u)}" rel="noopener">{e(t)}</a>' if u else e(t)
    ranked = sorted([r for r in rows if r.get("k")], key=lambda r: -r["k"])
    other = sorted([r for r in rows if not r.get("k")], key=lambda r: r["n"])
    top = ", ".join(f'{r["n"]} ({r["k"]})' for r in ranked[:3])
    low = ", ".join(f'{r["n"]} ({r["k"]})' for r in ranked[::-1][:3])
    def tr(r, i):
        return (f'<tr><td class="rk">{i}</td><td><b>{e(r["n"])}</b><small>{e(r.get("p") or "")}, {e(r.get("t") or "")}</small></td>'
                f'<td class="n k"><b>{r.get("k") or "–"}</b></td><td class="n">{a(r.get("xs"), m(r.get("x")))}<small>{e(str(r.get("y") or ""))}</small></td>'
                f'<td class="n">{a(r.get("as"), m(r.get("c")))}</td></tr>')
    mx = ranked[0]["k"]
    bars = "".join(f'<div class="br"><span>{e(r["n"])}</span><i><u style="width:{r["k"] / mx * 100:.1f}%"{' class="hi"' if r["k"] >= S["med_k"] else ''}></u></i><b>{r["k"]}</b></div>' for r in ranked)
    chart = (f'<figure class="bars" role="img" aria-label="Bar chart: adjunct courses equal to one year of chief executive pay, for {S["n"]} districts, from {ranked[0]["n"]} at {ranked[0]["k"]} down to {ranked[-1]["n"]} at {ranked[-1]["k"]}. Median {S["med_k"]}.">'
             f'<figcaption>Adjunct courses equal to one year of the chief executive\'s pay and benefits. Red bars are at or above the median of {S["med_k"]}.</figcaption>{bars}</figure>')
    body_rows = "".join(tr(r, i + 1) for i, r in enumerate(ranked)) + "".join(tr(r, "") for r in other)
    notes = " ".join(e(r["note"]) for r in rows if r.get("note"))
    return (ARTICLE_STYLE + '<style>.pt{width:100%;border-collapse:collapse;font-size:14px;margin:8px 0 6px}.pt th{text-align:left;color:#9aa0b8;font-weight:600;padding:6px 6px;border-bottom:1px solid #2a3249}'
            '.pt td{padding:7px 6px;border-bottom:1px solid #2a3249;vertical-align:top}.pt .n{text-align:right;white-space:nowrap}.pt th.n{text-align:right}.pt .rk{color:#9aa0b8;width:1.8em}.pt td.k b{font-size:17px;color:#ffb547}@media(max-width:560px){.pt{font-size:13px}.pt td,.pt th{padding:7px 4px}}'
            '.pt small{display:block;color:#9aa0b8;font-size:12px}.pt a{color:inherit}.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0 6px}'
            '.figs div{background:#171f33;border:1px solid #2a3249;border-radius:10px;padding:12px 14px}.figs b{display:block;font-size:26px}.figs span{color:#b3a3a8;font-size:14px}.wrap{overflow-x:auto}.bars{margin:18px 0 8px}.bars figcaption{color:#b3a3a8;font-size:14px;margin:0 0 10px}.br{display:grid;grid-template-columns:minmax(0,9.5em) 1fr 2.4em;gap:8px;align-items:center;font-size:12.5px;margin:3px 0}.br span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#b3a3a8}.br i{display:block;height:12px}.br u{display:block;height:12px;background:#5b7fb8;border-radius:2px}.br u.hi{background:#dc2626}.br b{text-align:right;font-size:13px}</style>'
            f'<h1>A year of executive pay buys {S["med_k"]} adjunct courses</h1>'
            f'<p class="byline">Rate My Administrator · {datetime.date.fromisoformat(pub).strftime("%B %-d, %Y")}</p>'
            '<img class="hero" src="/media/guides/executive-pay-vs-adjunct-pay.jpg" width="1200" height="675" '
            f'alt="A year of executive pay buys {S["med_k"]} adjunct courses. {S["med_k"]} courses is the median across {S["n"]} California community college districts, from {S["lo"]} to {S["hi"]}. Typical chief executive pay and benefits: {m(S["med_x"])}. Typical pay for one course taught by a new adjunct: {m(S["med_c"])}.">'
            f'<p>Many classes at California\'s community colleges are taught by part-time faculty, who are paid by the hour for each course they teach. We compared what each district pays a newly hired part-time instructor for one course with what it pays the person at the top. In the typical district, one year of the chief executive\'s pay and benefits equals the pay for about <b>{S["med_k"]} courses</b>.</p>'
            f'<div class="figs"><div><b>{S["med_k"]}</b><span>courses: median of {S["n"]} districts</span></div><div><b>{m(S["med_x"])}</b><span>typical chief executive pay and benefits</span></div>'
            f'<div><b>{m(S["med_c"])}</b><span>typical pay for one adjunct course</span></div></div>'
            f'<p>The range is wide. The highest ratios are at {top}. The lowest are at {low}.</p>'
            f'{chart}'
            '<p>The comparison is not a claim that a district could swap one for the other. It is a way to put two numbers that are rarely seen together side by side: what a district decides its leader is worth, and what it decides one course of teaching is worth.</p>'
            '<h2>Every district</h2><p class="t">Chief executive is the district chancellor, or the superintendent/president in a single-college district. Pay figures link to Transparent California; course pay links to the statewide survey.</p>'
            f'<div class="wrap"><table class="pt"><thead><tr><th></th><th>District</th><th class="n">Courses</th><th class="n">Pay and benefits</th><th class="n">One course</th></tr></thead><tbody>{body_rows}</tbody></table></div>'
            '<h2>How the numbers work</h2><ul>'
            '<li><b>Executive pay</b> is Transparent California\'s "total pay and benefits" for the most recent year listed for each district (2023 to 2025, shown under each figure). It includes benefits, so it is larger than salary alone. A few totals for presidents who left that year likely include separation payments.</li>'
            '<li><b>One adjunct course</b> is a 3-unit course taught by a newly hired part-time instructor with a master\'s degree (step 1). The hourly rate comes from one source for every district, the California Federation of Teachers\' 2024-25 statewide survey of part-time faculty pay, using the rate with office-hour pay included, which is what the district pays. The rate is multiplied by 52.5 hours: 3 hours a week for a 17.5-week semester, the survey\'s own convention.</li>'
            '<li>These are <b>lecture</b> rates: where we compared them with a district\'s own schedule (Chaffey\'s, for example), they match the lecture table, not the lab table. Lab courses usually pay less per hour, often around two-thirds to four-fifths of the lecture rate, so for a lab course the number of courses would be higher.</li>'
            '<li>Part-time faculty usually receive few or no benefits, so the comparison sets pay plus benefits on one side against pay alone on the other. That is how the two jobs are paid.</li>'
            '<li>The adjunct rates are from 2024-25, and many districts have raised them since. Where pay has gone up, today\'s figure would be lower than the one shown. Executive pay has also risen in most districts.</li>'
            f'<li>{notes}</li></ul>'
            '<h2>What you can do</h2><ul><li>Look up your own district in the table and check both sources.</li>'
            '<li>Ask your senate or union whether the district has adopted a pay-parity goal for part-time faculty, and how close it is.</li>'
            '<li>Pay is one measure of how a college values its people. How leaders treat them is another, and you can rate that anonymously on <a href="/">Rate My Administrator</a>.</li></ul>'
            '<h2>Sources</h2><ul class="src">'
            '<li><a href="https://www.cft.org/sites/main/files/file-attachments/cft_part-time-cc-faculty-salaries-2024-25_final.pdf" rel="noopener">California Federation of Teachers: Part-Time Faculty Salary Comparisons in the California Community Colleges 2024-25</a></li>'
            '<li><a href="https://transparentcalifornia.com/" rel="noopener">Transparent California: public pay records for each district (linked in the table)</a></li>'
            '<li><a href="https://github.com/ratemyadministrator/ratemyadministrator.github.io/blob/main/research/ca_ccd_pay_report.json" rel="noopener">The full data set behind this article</a></li></ul>')


PAY_PUB = "2026-12-11"
GUIDES.append((
    "executive-pay-vs-adjunct-pay",
    "A Year of Executive Pay Buys 100 Adjunct Courses: California Community Colleges | Rate My Administrator",
    "In the typical California community college district, the chief executive's yearly pay and benefits equals what the district pays a new part-time instructor for about 100 courses. Every district, with sources.",
    pay_report_body(PAY_PUB),
    {"@context": "https://schema.org", "@type": "NewsArticle",
     "headline": "A year of executive pay buys 100 adjunct courses",
     "image": ["https://ratemyadministrator.github.io/media/guides/executive-pay-vs-adjunct-pay.jpg"],
     "datePublished": PAY_PUB, "dateModified": PAY_PUB,
     "author": {"@type": "Organization", "name": "Rate My Administrator", "url": "https://ratemyadministrator.github.io/"},
     "publisher": {"@type": "Organization", "name": "Rate My Administrator", "logo": {"@type": "ImageObject", "url": "https://ratemyadministrator.github.io/icons/icon-512.png"}}},
    False,
    "/media/guides/executive-pay-vs-adjunct-pay.jpg"))

GUIDES.append((
    "adjunct-unpaid-hours-lawsuits",
    "Paid for the Class, Not the Work: California Adjuncts' Unpaid-Hours Lawsuits | Rate My Administrator",
    "Part-time community college faculty say grading, prep and student contact go unpaid. Long Beach agreed to pay $18 million. Where the statewide case stands, and what to ask your district.",
    ARTICLE_STYLE + """<h1>Paid for the class, not the work</h1>
<p class="byline">Rate My Administrator · December 16, 2026</p>
<img class="hero" src="/media/guides/adjunct-unpaid-hours-lawsuits.jpg" width="1200" height="675" alt="Paid for the class, not the work. April 2022: Long Beach adjuncts sue. February 2025: a judge rules they should be paid for out-of-class work. March 2025: statewide board stays in a second case. February 2026: Long Beach agrees to an 18 million dollar settlement. June 2026: at least five other lawsuits active.">
<p>A part-time instructor at a California community college is generally paid by the hour for time in front of a class. The lectures still have to be prepared, the exams graded and the student emails answered. Lawsuits across the state argue that this work has to be paid too.</p>
<p>These instructors are not a side group. As of fall 2025, more than two-thirds of the system's 60,000 academic employees were temporary or part-time, according to Chancellor's Office data reported by the Sacramento Bee.</p>
<h2>What happened in Long Beach</h2>
<p>In April 2022, two part-time professors, Karen Roberts and Seija Rohkea, sued the Long Beach Community College District. In February 2025, Superior Court Judge Stuart Rice ruled that adjuncts should be paid for work outside the classroom, including preparing lectures, grading and meeting with students. He wrote that he found "a myriad of problems" with the district's arguments. He also stayed the decision, so it did not take effect right away.</p>
<p>In February 2026 it was reported that the district had agreed to pay $18 million to settle the class action. The plaintiffs' court filing put the class at 1,456 members, each receiving more than $11,000. A district spokesperson said settling lets the district "avoid prolonged litigation and manage risk responsibly." A settlement needs a judge's approval, and a hearing was set for July 2026. We have not found a news report of how that hearing came out.</p>
<h2>The statewide case</h2>
<p>A separate case, brought by adjunct John Martin in Sacramento County, names community college districts and also the system's Board of Governors. The board argued that it is not the employer of part-time faculty, whose pay is bargained district by district.</p>
<p>In March 2025, Judge Jill H. Talley refused to take the board out of the case, writing that its oversight role creates "an obligation that extends to faculty wages." EdSource reported the ruling as holding that adjuncts are employees of the Board of Governors. Martin described it as a major step but not a final resolution, saying the case could still have to be decided at trial. We found no report of a final judgment as of December 2026.</p>
<h2>More districts in court</h2>
<p>In June 2026, the Sacramento Bee reported at least five other active lawsuits over the same issue, against the Board of Governors or specific districts. Together they named about a third of the system's 73 districts. Responses differed: Santa Clarita had already negotiated a settlement, while others, including Mt. San Antonio and San Diego, denied the allegations.</p>
<p>The Bee also showed what classroom-hour pay looks like. In the Shasta district, where part-time rates ran $67 to $85 an hour in 2025–26, someone teaching three three-unit classes would be paid about $600 to $765 a week.</p>
<h2>What you can do</h2>
<ul>
<li><b>Read your contract.</b> Find out exactly which hours your district pays for, and whether prep, grading or office hours are among them.</li>
<li><b>Ask your district in writing</b> whether pay for out-of-class work is being bargained, and whether the district is named in one of these lawsuits.</li>
<li><b>Keep your own record of hours.</b> A plaintiffs' attorney told the Bee that many districts do not track what part-timers work outside class.</li>
<li><b>Talk to your union</b> before acting on any of this. It is general information, not legal advice.</li>
<li>If you work for or with a California community college, you can also rate its administrators anonymously on <a href="/">Rate My Administrator</a>. No account is needed.</li>
</ul>
<h2>Sources</h2>
<ul class="src">
<li><a href="https://laist.com/news/education/community-college-adjunct-professors-optimistic-as-two-lawsuits-over-pay-progress" rel="noopener">EdSource via LAist: two lawsuits over adjunct pay progress (June 2025)</a></li>
<li><a href="https://lbpost.com/news/education/lbcc-minimum-wage-part-time-professor-lawsuit-ruling" rel="noopener">EdSource via Long Beach Post: judge's ruling (February 2025)</a></li>
<li><a href="https://lbpost.com/news/education/lbcc-adjunct-lawsuit-settlement" rel="noopener">EdSource via Long Beach Post: $18 million settlement (February 2026)</a></li>
<li><a href="https://www.cta.org/educator/posts/lbcc-chi-part-time-faculty-lawsuit-update" rel="noopener">California Teachers Association: Long Beach case update (April 2026)</a></li>
<li><a href="https://cpfa.org/a-third-of-california-community-college-districts-sued-by-part-time-faculty/" rel="noopener">Sacramento Bee, reprinted by the California Part-time Faculty Association (June 2026)</a></li>
<li><a href="https://www.sdafa.org/part-time-lawsuits-cause-union-crisis/" rel="noopener">San Diego Adjunct Faculty Association: statement from John Martin (May 2025)</a></li>
</ul>""",
    {"@context": "https://schema.org", "@type": "NewsArticle",
     "headline": "Paid for the class, not the work",
     "image": ["https://ratemyadministrator.github.io/media/guides/adjunct-unpaid-hours-lawsuits.jpg"],
     "datePublished": "2026-12-16", "dateModified": "2026-12-16",
     "author": {"@type": "Organization", "name": "Rate My Administrator", "url": "https://ratemyadministrator.github.io/"},
     "publisher": {"@type": "Organization", "name": "Rate My Administrator", "logo": {"@type": "ImageObject", "url": "https://ratemyadministrator.github.io/icons/icon-512.png"}}},
    False,
    "/media/guides/adjunct-unpaid-hours-lawsuits.jpg"))

COLL_PUB = "2026-12-18"
GUIDES.append((
    "weaponized-professionalism-collegiality",
    "When \"Professionalism\" Becomes a Weapon: Collegiality, Civility and Dissent in Higher Ed | Rate My Administrator",
    "Collegiality, civility and professionalism sound like virtues. Vague enough, they become tools for punishing dissent. What the AAUP and the courts say, recent cases, California's rules, and what to do if it happens to you.",
    ARTICLE_STYLE + """<h1>When "professionalism" becomes a weapon</h1>
<p class="byline">Rate My Administrator · """ + datetime.date.fromisoformat(COLL_PUB).strftime("%B %-d, %Y") + """</p>
<img class="hero" src="/media/guides/weaponized-professionalism-collegiality.jpg" width="1200" height="675" alt="When professionalism becomes a weapon. 1999: the AAUP warns against collegiality as a separate criterion. $875,000: Illinois settlement after a job offer was withdrawn over civility. 90 days: written notice California requires before charges of unprofessional conduct against community college faculty.">
<p>Nobody argues against collegiality. Working well with others, showing respect, keeping disagreements professional: these are part of the job, and most people in higher education value them. The trouble starts when the words stop describing behavior and start being used as a verdict. "Not collegial." "Unprofessional." "Uncivil." None of those names a specific act, and that vagueness is what makes them useful against someone who has raised a concern, filed a grievance or asked an inconvenient question in a meeting.</p>
<h2>What the faculty profession's own standards say</h2>
<p>The American Association of University Professors (AAUP) took this up in its 1999 statement <i>On Collegiality as a Criterion for Faculty Evaluation</i>, revised in 2016. It does not dismiss collegiality. It says collaboration and constructive cooperation matter, and that they already show up in how faculty are judged on teaching, scholarship and service. What it opposes is treating collegiality as a separate, fourth category.</p>
<p>The reasons are blunt. "Historically, 'collegiality' has not infrequently been associated with ensuring homogeneity," the statement says. It warns that collegiality can be confused with expecting a faculty member to show enthusiasm, a "constructive attitude" that will "foster harmony," or excessive deference to administrators, and calls such expectations "flatly contrary to elementary principles of academic freedom, which protect a faculty member's right to dissent from the judgments of colleagues and administrators." A separate collegiality standard, it adds, "holds the potential of chilling faculty debate and discussion," and "criticism and opposition do not necessarily conflict with collegiality." Its conclusion: an absence of collegiality "ought never, by itself," be the basis for nonreappointment, denial of tenure or dismissal.</p>
<p>The AAUP has said much the same about civility, warning that "lack of collegiality or incivility may easily become a pretext" for punishing faculty who hold unpopular views, and that the manner of someone's speech is rarely a fair measure of their fitness for the job.</p>
<h2>The courts have mostly let it stand</h2>
<p>Professional standards are one thing; the law is another. Courts have generally allowed colleges to weigh collegiality, even when it is not written into the criteria. In <i>University of Baltimore v. Iz</i> (1998), a business professor was denied tenure partly over her ability to work with colleagues. A jury had awarded her $425,000 for breach of contract. Maryland's appeals court reversed, holding that the university could consider collegiality because its tenure policy did not exclude it. Earlier federal cases, including <i>Mayberry v. Dees</i> (1981), point the same way.</p>
<p>That is why the label matters so much. If "not collegial" can carry a tenure denial in court, it can carry a reprimand, a poor evaluation or a nonrenewal with even less scrutiny.</p>
<h2>When "civility" made the news</h2>
<p><b>University of Illinois, 2014.</b> Steven Salaita had accepted a tenured job when the chancellor withdrew the offer over his tweets criticizing Israel during the war in Gaza. The AAUP's investigation noted that statements by the chancellor and trustees "insisted that 'civility' was a standard by which the fitness of a scholar and teacher could be judged." The AAUP censured the university, the chancellor resigned in 2015, and Illinois paid $875,000 to settle his lawsuits.</p>
<p><b>Collin College, Texas, 2021–2023.</b> The community college let go of several faculty members who had criticized its pandemic response, worked to organize a faculty association or spoke publicly on other issues. Historian Lora Burnett, who had tweeted criticism of the administration and of then–Vice President Mike Pence, accepted $70,000 plus attorney's fees to end her lawsuit in 2022. Education professor Suzanne Jones, a 20-year faculty member, was reinstated under a settlement that included a two-year, $230,000 contract and $145,000 for her lawyers. The AAUP censured the college in April 2023. A third professor, Michael Phillips, lost at trial that November: the jury found the president would have made the same decision even without the professor's speech. Different outcomes, one pattern: personnel language on one side, a record of speaking up on the other.</p>
<h2>Who tends to get the label</h2>
<p>Research suggests the burden does not fall evenly. A 2024 study in the <i>Review of Higher Education</i> by LaWanda Ward, Leandra Cate and Karly Ford interviewed 20 pre-tenure women faculty, both women of color and white women, at a public research university. Asked how collegiality worked in their careers, they described it with "weapon and survival metaphors," and the researchers found it made a race- and gender-linked difference in tenure decisions, applied inconsistently. It is one qualitative study, not proof of a national pattern, but it fits what the AAUP warned about: a standard nobody can define is easiest to apply to people who already stand out.</p>
<h2>If you work at a California community college</h2>
<p>State law gives community college faculty two protections worth knowing.</p>
<ul>
<li><b>"Unprofessional conduct" has a legal meaning and a notice requirement.</b> Education Code section 87732 lists "immoral or unprofessional conduct" as a cause for dismissal. Under section 87734, a district board cannot act on a charge of unprofessional conduct unless the employee got written notice at least 90 days earlier, specifying the conduct "with specific instances of behavior and with particularity," enough to give the employee a chance to correct it. A general complaint about tone or attitude is not that.</li>
<li><b>Speech about teaching and governance has First Amendment weight.</b> In <i>Demers v. Austin</i> (2014), the Ninth Circuit, whose rulings bind federal courts in California, held that public college faculty speech "related to scholarship or teaching" can be protected even when it is part of the job. The case involved a professor's proposal to restructure his own school, the kind of governance speech that often draws "not a team player" criticism.</li>
</ul>
<p>Classified staff and managers are covered by different rules. Check your contract, your district's board policies and, for managers, your employment agreement.</p>
<h2>Signs the label is doing the work</h2>
<ul>
<li>The criticism follows soon after you raised a concern, filed a grievance or disagreed in a meeting.</li>
<li>No specific act is named: just "tone," "attitude," "negativity" or "not a team player."</li>
<li>Others who behave the same way are not criticized.</li>
<li>A new expectation or policy appears after you speak up.</li>
<li>The complaint is about how you said something, while the substance goes unanswered.</li>
</ul>
<h2>What you can do</h2>
<ul>
<li><b>Ask for specifics in writing:</b> what was said or done, when, and which policy it violated.</li>
<li><b>Keep your own record</b> of dates, meetings, emails and who was present, starting now.</li>
<li><b>Ask whether you can bring a union representative</b> to any meeting that could lead to discipline, and talk to your union or senate before you respond.</li>
<li><b>Answer in writing,</b> calmly and briefly, so your side is in the file.</li>
<li><b>Read the discipline and evaluation articles of your contract.</b> Know what process is required before anything goes in your file.</li>
<li>This is general information, not legal advice.</li>
</ul>
<p>Collegiality runs both ways. On <a href="/">Rate My Administrator</a>, faculty and staff rate administrators on respect, communication and retaliation, anonymously and without an account. If someone with power over your evaluations uses "professionalism" as a weapon, that is exactly the kind of experience the ratings are meant to record.</p>
<h2>Sources</h2>
<ul class="src">
<li><a href="https://www.aaup.org/sites/default/files/JA17_Collegiality.pdf" rel="noopener">AAUP: On Collegiality as a Criterion for Faculty Evaluation (1999, revised 2016)</a></li>
<li><a href="https://www.aaup.org/civility" rel="noopener">AAUP: Civility</a></li>
<li><a href="https://law.justia.com/cases/maryland/court-of-special-appeals/1998/828s97.html" rel="noopener">University of Baltimore v. Iz, Maryland Court of Special Appeals (1998)</a></li>
<li><a href="https://www.insidehighered.com/news/2015/11/13/u-illinois-settles-professor-unhired-controversial-comments-twitter" rel="noopener">Inside Higher Ed: Illinois settles with Steven Salaita (2015)</a></li>
<li><a href="https://www.courthousenews.com/mystery-in-professors-firing-unraveled/" rel="noopener">Courthouse News: the AAUP report on "civility" at Illinois</a></li>
<li><a href="https://thefire.org/news/victory-collin-college-pay-thousands-history-professor-fired-tweets" rel="noopener">FIRE: Collin College to pay Lora Burnett (2022)</a></li>
<li><a href="https://www.keranews.org/education/2022-11-03/former-professor-wins-back-job-and-money-in-victory-over-collin-college" rel="noopener">KERA: Suzanne Jones reinstated (2022)</a></li>
<li><a href="https://www.texastribune.org/2023/11/14/collin-college-free-speech-lawsuit-2/" rel="noopener">Texas Tribune: jury rules against Michael Phillips (2023)</a></li>
<li><a href="https://www.thefire.org/cases/phillips-v-collin-community-college-district-history-professor-fired-talking-about-history" rel="noopener">FIRE: Phillips v. Collin College, including the AAUP censure</a></li>
<li><a href="https://pure.psu.edu/en/publications/culture-of-hegemonic-collegiality-pre-tenure-women-faculty-experi/" rel="noopener">Ward, Cate and Ford: Culture of Hegemonic Collegiality, Review of Higher Education (2024)</a></li>
<li><a href="https://www.westhillscollege.com/district/administration/board-of-trustees/AP7360DisciplineandDismissalAcademicEmployees.pdf" rel="noopener">California Education Code 87732 and 87734, as quoted in a district discipline procedure</a></li>
<li><a href="https://www.aaup.org/node/2821" rel="noopener">AAUP: Demers v. Austin (Ninth Circuit, 2014)</a></li>
</ul>""",
    {"@context": "https://schema.org", "@type": "NewsArticle",
     "headline": "When \"professionalism\" becomes a weapon",
     "image": ["https://ratemyadministrator.github.io/media/guides/weaponized-professionalism-collegiality.jpg"],
     "datePublished": COLL_PUB, "dateModified": COLL_PUB,
     "author": {"@type": "Organization", "name": "Rate My Administrator", "url": "https://ratemyadministrator.github.io/"},
     "publisher": {"@type": "Organization", "name": "Rate My Administrator", "logo": {"@type": "ImageObject", "url": "https://ratemyadministrator.github.io/icons/icon-512.png"}}},
    False,
    "/media/guides/weaponized-professionalism-collegiality.jpg"))

LAB_PUB = "2026-12-23"
GUIDES.append((
    "lab-vs-lecture-pay",
    "Lab Hours, Lecture Hours: Why Some California Adjuncts Are Paid Less for Labs | Rate My Administrator",
    "Many California community college districts pay a lab hour at a fraction of a lecture hour. What the union table shows, what faculty groups say about it, and what to ask your own district.",
    ARTICLE_STYLE + """<h1>An hour in lab, an hour in lecture: not always paid the same</h1>
<p class="byline">Rate My Administrator · December 23, 2026</p>
<img class="hero" src="/media/guides/lab-vs-lecture-pay.jpg" width="1200" height="675" alt="An hour in lab, an hour in lecture: not always paid the same. Lab pay as a share of lecture pay, from a union-compiled table collected in October 2021: 100 percent in Los Angeles and Napa, 80 percent in San Mateo and Peralta, 75 percent in Gavilan, Pasadena, Rio Hondo and Shasta, about 67 percent in Hartnell, College of the Desert and Copper Mountain.">
<p>At many California community colleges, a part-time instructor who teaches a lab is paid less per hour than one who teaches a lecture. The difference is built into pay schedules as a "load factor": a lab hour counts as some fraction of a lecture hour. Faculty groups say the fraction is out of date. Districts set it through bargaining, so it varies widely.</p>
<h2>What the table shows</h2>
<p>The most complete comparison we found is a table that AFT 1493 (the San Mateo faculty union) publishes. It says the table was collected in October 2021 by the Cuesta College Federation of Teachers from district websites and contracts, with some later updates, and warns that it may contain errors. It is a union document and several years old, so check your own district's current contract. Some examples from it:</p>
<ul>
<li><b>100%:</b> Los Angeles and Napa (all labs), Contra Costa, El Camino, Cerritos and Mt. San Antonio, among others.</li>
<li><b>80%:</b> San Mateo ("most academic labs") and Peralta.</li>
<li><b>75%:</b> Gavilan (listed as 75% for science and 65–75% for other labs), Pasadena, Rio Hondo, Shasta, State Center, Taft and others.</li>
<li><b>About 67–71%:</b> Hartnell (66.7%), College of the Desert (67%), Copper Mountain (67%), Sierra (70%) and Ohlone (71%).</li>
</ul>
<p>Some districts split labs by type. Santa Rosa, for example, lists 100% for labs with experiments and written work, 80% for clinical labs and 75% for skills labs. The table lists San Diego under both 100% and 83%, so we have left it out of the chart.</p>
<h2>What it looks like in dollars</h2>
<p>Gavilan College publishes both schedules. For fall 2026, its part-time credit lecture schedule starts at $81.47 an hour (Track I, step 1) and its part-time lab schedule at $71.14, which is about 87% of the lecture figure. That is higher than the 75% listed for Gavilan in the 2021 table, so schedules may have changed or be structured differently from the table. Santa Rosa Junior College publishes a separate "0.75 laboratory" hourly schedule for adjunct, summer and overload work, effective August 2021. We did not compare it with a lecture rate.</p>
<p>As a simple illustration only, not any district's actual rate: if lecture pays $80 an hour and a lab is paid at 75%, a 3-hour weekly lab over a 17.5-week term pays $3,150 instead of $4,200, a difference of $1,050 for one section.</p>
<h2>Why labs are paid less, according to faculty groups</h2>
<p>AFT 1493 says labs get smaller load factors "because they are presumed to be less work than lecture," and calls that presumption erroneous. It cites research by AFT 2121 (City College of San Francisco) describing the idea as an artifact of an older university model, in which professors lectured while others supervised students directly. It also points out that the state funds lab and lecture classes at the same level. These are the unions' arguments, and we did not find a district or primary source explaining the origin of the lower factor.</p>
<p>The same page says the American Chemical Society (2009), the American Association of Physics Teachers (2002) and the Academic Senate for California Community Colleges (Resolution 19.02, Spring 2016) have supported equal weighting of lab and lecture. It says at least 19 California districts give equal credit for some disciplines. Faculty in career technical fields such as welding, automotive and horticulture often point out that their labs involve hands-on supervision, equipment and safety responsibilities. That is a common faculty argument, and the pay schedules above do not measure it.</p>
<h2>What you can do</h2>
<ul>
<li><b>Find your district's lab factor.</b> Look in the part-time salary schedule and the contract article on pay for lab and activity hours.</li>
<li><b>Ask what the factor is based on.</b> Ask in writing whether the district has reviewed it, and whether it differs by discipline.</li>
<li><b>Raise it through your union or senate.</b> Compare your district's factor with neighboring districts using the sources below.</li>
<li><b>Talk to your union</b> before acting. This is general information, not legal advice.</li>
<li>If you work at a California community college, you can also rate its administrators anonymously on <a href="/">Rate My Administrator</a>. No account is needed.</li>
</ul>
<h2>Sources</h2>
<ul class="src">
<li><a href="https://aft1493.org/load-factors-for-lab-vs-lecture-in-contract-language/" rel="noopener">AFT 1493: lecture-lab ratio percentages in California community colleges (table collected October 2021)</a></li>
<li><a href="https://aft1493.org/action-update-smcccd-lab-rates-are-shamefully-low/" rel="noopener">AFT 1493: SMCCCD lab rates are shamefully low</a></li>
<li><a href="https://www.gavilan.edu/jobs/salary/docs/Faculty-Salary-2026-2027.pdf" rel="noopener">Gavilan College: faculty salary schedules 2026–2027</a></li>
<li><a href="https://hr.santarosa.edu/sites/hr.santarosa.edu/files/documents/Faculty%20Laboratory%20.75%20Hourly%20Schedule%20IV%20Fall%202021.pdf" rel="noopener">Santa Rosa Junior College: 0.75 laboratory hourly schedule (August 2021)</a></li>
<li><a href="https://www.cft.org/sites/main/files/file-attachments/cft_part-time-cc-faculty-salaries-2024-25_final.pdf" rel="noopener">California Federation of Teachers: part-time community college faculty salaries 2024–25</a></li>
</ul>""",
    {"@context": "https://schema.org", "@type": "NewsArticle",
     "headline": "An hour in lab, an hour in lecture: not always paid the same",
     "image": ["https://ratemyadministrator.github.io/media/guides/lab-vs-lecture-pay.jpg"],
     "datePublished": LAB_PUB, "dateModified": LAB_PUB,
     "author": {"@type": "Organization", "name": "Rate My Administrator", "url": "https://ratemyadministrator.github.io/"},
     "publisher": {"@type": "Organization", "name": "Rate My Administrator", "logo": {"@type": "ImageObject", "url": "https://ratemyadministrator.github.io/icons/icon-512.png"}}},
    False,
    "/media/guides/lab-vs-lecture-pay.jpg"))

def config():
    src = open(os.path.join(ROOT, "config.js")).read()
    url = re.search(r'supabaseUrl:\s*"([^"]+)"', src).group(1)
    key = re.search(r'supabasePublishableKey:\s*"([^"]+)"', src).group(1)
    return url, key


def fetch_all(url, key, path):
    rows, start = [], 0
    while True:
        req = urllib.request.Request(f"{url}/rest/v1/{path}", headers={
            "apikey": key, "Authorization": f"Bearer {key}", "Range": f"{start}-{start + 999}"})
        with urllib.request.urlopen(req, timeout=60) as r:
            batch = json.load(r)
        rows += batch
        if len(batch) < 1000:
            return rows
        start += 1000


# Reviewer details: broad groups only, shown only once an administrator has MIN_DETAIL_N reviews; month, never day.
MIN_DETAIL_N = 3
ROLE_GROUP = {"Full-time faculty": "Faculty", "Part-time / adjunct faculty": "Faculty", "Department chair": "Faculty",
              "Counselor / librarian": "Faculty", "Classified staff": "Staff"}
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def reviewer_line(r, n):
    d = (r.get("posted_month") or r.get("created_at") or "")[:7]
    when = f"{MONTHS[int(d[5:7]) - 1]} {d[:4]}" if len(d) == 7 else ""
    if n < MIN_DETAIL_N:
        return " · ".join(x for x in ["Anonymous reviewer", when] if x)
    role = r.get("role_group") or ROLE_GROUP.get(r.get("role") or "", r.get("role") or "")
    parts = [r.get("emp_status"), role, r.get("years"), when]
    return " · ".join(x for x in parts if x and x != "Prefer not to say")


def slugify(s):
    s = re.sub(r"[^a-z0-9]+", "-", s.lower().replace("&", "and")).strip("-")
    return s[:80] or "x"


def fmt(x):
    return f"{float(x):.1f}" if x is not None else "–"


CSS = """
:root{--bg:#0b1326;--card:#171f33;--fg:#dae2fd;--muted:#b3a3a8;--faint:#9a9cb3;--line:#2a3249;--red:#dc2626;--blue:#7cb7ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
a{color:var(--blue)}main{max-width:860px;margin:0 auto;padding:20px 16px 60px}
header{border-bottom:1px solid var(--line);padding:14px 16px}header a{color:var(--fg);text-decoration:none;font-weight:800;letter-spacing:.02em}
header b{background:var(--red);color:#fff;padding:2px 8px;border-radius:4px;margin-left:6px}
h1{font-size:1.7rem;line-height:1.2;margin:18px 0 6px}h2{font-size:1.15rem;margin:28px 0 8px;color:var(--fg)}
.sub,.crumb{color:var(--faint);font-size:.92rem}.crumb a{color:var(--faint)}
.btn{display:inline-block;background:var(--red);color:#fff;text-decoration:none;font-weight:700;padding:10px 16px;border-radius:8px;margin:12px 8px 0 0}
.btn.alt{background:transparent;border:1px solid var(--line);color:var(--fg)}
ul.list{list-style:none;padding:0;margin:0}ul.list li{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:8px 0}
.t{color:var(--muted);font-size:.92rem}.r{float:right;color:var(--fg);font-weight:700}
table{width:100%;border-collapse:collapse}td{padding:6px 0;border-bottom:1px solid var(--line)}td.n{text-align:right;font-weight:700}
blockquote{margin:10px 0;background:var(--card);border-left:3px solid var(--red);padding:10px 14px;border-radius:6px;white-space:pre-wrap}
.intro{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:14px 0 4px;font-size:.95rem}
.intro .btn{margin:10px 8px 0 0;padding:8px 14px}
details.qa{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:8px 0}details.qa summary{cursor:pointer;font-weight:600}details.qa p{margin:8px 0 0;color:var(--muted)}
footer{color:var(--faint);font-size:.85rem;margin-top:40px;border-top:1px solid var(--line);padding-top:14px}
"""


INTRO = """<div class="intro">Anonymously rate college deans, vice presidents, presidents and trustees. Faculty, staff, students and community members can post; no account, no email.<br>
<a class="btn" href="/#institutions">Rate an administrator</a><a class="btn alt" href="/">Go to the main site</a></div>"""


def page(title, desc, path, body, jsonld=None, intro=True, image=None):
    img = f"{SITE}{image}" if image else f"{SITE}/media/share-card.jpg"
    ld = f'<script type="application/ld+json">{json.dumps(jsonld)}</script>' if jsonld else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{SITE}{path}"><meta name="theme-color" content="#0b1326">
<link rel="icon" href="/icons/favicon-32.png"><link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(desc)}">
<meta property="og:url" content="{SITE}{path}"><meta property="og:image" content="{img}">
<meta property="og:image:width" content="1200"><meta property="og:image:height" content="675">
<meta name="twitter:card" content="summary_large_image"><meta name="robots" content="max-image-preview:large">
<style>{CSS}</style>{ld}</head><body>
<header><a href="/">RATE MY<b>ADMINISTRATOR</b></a></header><main>
{INTRO if intro else ""}{body}
<footer>Rate My Administrator is an independent project, not affiliated with any college, district or union.
Reviews are anonymous opinions of the people who posted them. <a href="/#how">How it works, terms and removal requests</a> · <a href="/guides/faq/">FAQ</a> · <a href="/guides/how-to-post-safely/">How to post safely (video)</a> · <a href="https://bsky.app/profile/ratemyadmin.bsky.social" rel="noopener noreferrer">Follow on Bluesky</a> · <a href="/guides/">Articles and guides</a>.</footer>
</main></body></html>"""


def write(rel, text):
    p = os.path.join(ROOT, rel.strip("/"), "index.html") if not rel.endswith(".xml") else os.path.join(ROOT, rel.strip("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(text)


def main():
    url, key = config()
    d = json.load(open(os.path.join(ROOT, "data/directory.json")))
    inst = {r[0]: {"id": r[0], "name": r[1], "city": r[2], "state": r[3]} for r in d["inst"]}
    admins = fetch_all(url, key, "admins?select=id,name,title,level,inst_id,also_inst&status=eq.active&order=name")
    summary = {s["id"]: s for s in fetch_all(url, key, "admin_summary?select=*")}
    reviewed = list(summary)
    reviews = {}
    for i in range(0, len(reviewed), 100):
        ids = ",".join(reviewed[i:i + 100])
        try:  # coarse public columns (role_group, posted_month); older database falls back
            rows = fetch_all(url, key, f"reviews?select=admin_id,body,verdict,role_group,emp_status,years,posted_month&admin_id=in.({ids})&order=posted_month.desc")
        except urllib.error.HTTPError:
            rows = fetch_all(url, key, f"reviews?select=admin_id,body,verdict,role,emp_status,years,created_at&admin_id=in.({ids})&order=created_at.desc")
        for r in rows:
            reviews.setdefault(r["admin_id"], []).append(r)
    print(f"{len(admins)} listings, {len(summary)} reviewed")

    by_inst = {}
    for a in admins:
        for iid in [a["inst_id"]] + (a.get("also_inst") or []):
            if iid in inst:
                by_inst.setdefault(iid, []).append(a)

    slugs, used = {}, set()
    for iid in sorted(by_inst, key=lambda i: inst[i]["name"]):
        s = slugify(inst[iid]["name"])
        if s in used:
            s = slugify(f'{inst[iid]["name"]} {inst[iid]["state"]}')
        used.add(s)
        slugs[iid] = s

    def overall(s):
        vals = [float(s[f"avg_{k}"]) for k, _ in METRICS if s.get(f"avg_{k}") is not None]
        return sum(vals) / len(vals) if vals else None

    admin_slug = {}
    for aid in summary:
        a = next((x for x in admins if x["id"] == aid), None)
        if a and a["inst_id"] in inst:
            admin_slug[aid] = f'{slugify(a["name"])}-{slugify(inst[a["inst_id"]]["name"])}'[:110] + "-" + aid[:6]

    today = datetime.date.today().isoformat()
    urls = [(f"{SITE}/", today), (f"{SITE}/colleges/", today)]

    # One page per college
    for iid, lst in by_inst.items():
        i, path = inst[iid], f"/colleges/{slugs[iid]}/"
        n_rev = sum(summary[a["id"]]["n"] for a in lst if a["id"] in summary)
        body = [f'<p class="crumb"><a href="/colleges/">Colleges</a> › {esc(i["state"])}</p>',
                f'<h1>{esc(i["name"])} administrator reviews</h1>',
                f'<p class="sub">{esc(i["city"] or "")}{", " if i["city"] else ""}{esc(i["state"])} · {len(lst)} administrators and trustees listed · '
                f'{n_rev} review{"s" if n_rev != 1 else ""}</p>',
                f'<p>Anonymous ratings of the deans, vice presidents, president and trustees at {esc(i["name"])}, from faculty, staff, students and community members, current and retired. '
                f'No account and no work email needed.</p>',
                f'<a class="btn" href="/?inst={iid}">Rate an administrator here</a>']
        if n_rev == 0:
            body.insert(4, f'<p style="background:var(--card);border:1px solid var(--line);border-left:3px solid var(--red);border-radius:8px;padding:12px 14px">'
                           f'<b>No one has rated {esc(i["name"])} leadership yet.</b> Be the first. It takes about two minutes, '
                           f'and nothing about you is collected: no account, no email, no IP address.</p>')
        for lv in LEVEL_ORDER:
            group = [a for a in lst if a["level"] == lv]
            if not group:
                continue
            body.append(f'<h2>{LEVEL[lv]}</h2><ul class="list">')
            for a in group:
                s = summary.get(a["id"])
                score = f'<span class="r">{fmt(overall(s))} / 5 · {s["n"]} review{"s" if s["n"] != 1 else ""}</span>' if s else '<span class="r t">No reviews yet</span>'
                link = f'/reviews/{admin_slug[a["id"]]}/' if a["id"] in admin_slug else f'/?admin={a["id"]}'
                body.append(f'<li>{score}<a href="{link}">{esc(a["name"])}</a><div class="t">{esc(a["title"])}</div></li>')
            body.append("</ul>")
        desc = f'Anonymous reviews of administrators and trustees at {i["name"]}: deans, vice presidents, president and board, rated by faculty, staff, students and community members.'
        write(path, page(f'{i["name"]} Administrator Reviews | Rate My Administrator', desc, path, "\n".join(body),
                         {"@context": "https://schema.org", "@type": "CollegeOrUniversity", "name": i["name"],
                          "address": {"@type": "PostalAddress", "addressLocality": i["city"], "addressRegion": i["state"]}}))
        urls.append((SITE + path, today))

    # One page per reviewed administrator
    for aid, slug in admin_slug.items():
        a = next(x for x in admins if x["id"] == aid)
        s, i, path = summary[aid], inst[a["inst_id"]], f"/reviews/{slug}/"
        rows = "".join(f'<tr><td>{lbl}</td><td class="n">{fmt(s.get("avg_" + k))}</td></tr>' for k, lbl in METRICS if s.get("avg_" + k) is not None)
        renew = f'{round(100 * s["yes"] / s["votes"])}% would endorse renewal ({s["votes"]} votes)' if s["votes"] else ""
        revs = reviews.get(aid, [])
        quotes = "".join(f'<blockquote>{esc(r["body"])}<div class="t">{esc(reviewer_line(r, len(revs)))}</div></blockquote>' for r in [x for x in revs if (x.get("body") or "").strip()][:20])
        body = (f'<p class="crumb"><a href="/colleges/">Colleges</a> › <a href="/colleges/{slugs[a["inst_id"]]}/">{esc(i["name"])}</a></p>'
                f'<h1>{esc(a["name"])}</h1><p class="sub">{esc(a["title"])} · {esc(i["name"])}</p>'
                f'<p><b>{fmt(overall(s))} / 5</b> overall from {s["n"]} anonymous review{"s" if s["n"] != 1 else ""}. {renew}</p>'
                f'<a class="btn" href="/?admin={aid}">Rate {esc(a["name"].split()[0])}</a><a class="btn alt" href="/?admin={aid}">All ratings and details</a>'
                f'<h2>Ratings</h2><table>{rows}</table><h2>What people say</h2>{quotes}')
        desc = f'{s["n"]} anonymous review{"s" if s["n"] != 1 else ""} of {a["name"]}, {a["title"]} at {i["name"]}, by faculty, staff, students and community members.'
        write(path, page(f'{a["name"]}, {i["name"]}: Reviews | Rate My Administrator', desc, path, body))
        urls.append((SITE + path, (s.get("last_at") or today)[:10]))

    # College index
    items = "".join(f'<li><span class="r t">{len(by_inst[iid])} listed</span><a href="/colleges/{slugs[iid]}/">{esc(inst[iid]["name"])}</a>'
                    f'<div class="t">{esc(inst[iid]["city"] or "")}, {esc(inst[iid]["state"])}</div></li>'
                    for iid in sorted(by_inst, key=lambda x: inst[x]["name"]))
    write("/colleges/", page("All colleges and administrators | Rate My Administrator",
                             "Find your college and anonymously rate its deans, vice presidents, president and trustees.",
                             "/colleges/", f'<h1>All colleges</h1><p class="sub">{len(by_inst)} colleges with administrators listed, A to Z. Tap your college to see '
                                           f'its administrators and their ratings. Not listed? <a href="/#institutions">Search all 3,239 colleges</a> '
                                           f'and add an administrator yourself.</p><ul class="list">{items}</ul>'))

    for slug, title, desc, body, *extra in GUIDES:
        path = f"/guides/{slug}/"
        write(path, page(title, desc, path, body, extra[0] if extra else None, extra[1] if len(extra) > 1 else True, extra[2] if len(extra) > 2 else None))
        urls.append((SITE + path, today))

    # Articles and guides index, plus latest.json for the home page card
    arts, guides = [], []
    for slug, title, desc, body, *extra in GUIDES:
        short = title.split(" | ")[0]
        ld = extra[0] if extra else None
        if len(extra) > 2 and extra[2]:
            arts.append({"slug": slug, "title": re.sub(r"<[^>]+>", "", (ld or {}).get("headline") or short), "desc": desc,
                         "image": extra[2], "date": (ld or {}).get("datePublished", "")})
        else:
            guides.append((slug, short, desc))
    arts.sort(key=lambda a: a["date"], reverse=True)
    def nice(d):
        try:
            return datetime.date.fromisoformat(d).strftime("%B %-d, %Y")
        except Exception:
            return ""
    art_html = "".join(f'<a class="art" href="/guides/{a["slug"]}/"><img src="{a["image"]}" alt="" width="1200" height="675" loading="lazy">'
                       f'<span><b>{esc(a["title"])}</b><span class="t">{nice(a["date"])}</span><span class="t">{esc(a["desc"])}</span></span></a>' for a in arts)
    g_html = "".join(f'<li><a href="/guides/{g}/">{esc(t)}</a><div class="t">{esc(d)}</div></li>' for g, t, d in guides)
    write("/guides/", page("Articles and guides | Rate My Administrator",
                           "Articles and plain-language guides on administrator accountability, shared governance, faculty rights and posting anonymous reviews safely.",
                           "/guides/", '<style>.art{display:flex;flex-direction:column;gap:8px;color:inherit;text-decoration:none;margin:0 0 22px}.art img{width:100%;height:auto;border-radius:12px}.art b{font-size:19px}.art:hover b{text-decoration:underline}.art .t{display:block;margin-top:3px}</style>'
                           f'<h1>Articles and guides</h1><p class="sub">New articles every week on how colleges are run and how faculty and staff can hold leaders accountable.</p>'
                           f'<h2>Articles</h2>{art_html}<h2>Guides</h2><ul class="list">{g_html}</ul>'))
    urls.append((SITE + "/guides/", today))
    def show_date(d):
        try:
            return datetime.date.fromisoformat(d).strftime("%b %-d, %Y")
        except Exception:
            return ""
    listing = [dict(a, date=show_date(a["date"])) for a in arts] + [
        {"slug": g, "title": t, "desc": d, "image": "", "date": ""} for g, t, d in guides if g not in ("faq", "how-to-post-safely")]
    with open(os.path.join(ROOT, "guides", "latest.json"), "w") as f:
        json.dump(listing, f)

    sm = "".join(f"<url><loc>{u}</loc><lastmod>{m}</lastmod></url>" for u, m in urls)
    write("sitemap.xml", f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{sm}</urlset>')
    print(f"wrote {len(by_inst)} college pages, {len(admin_slug)} review pages, {len(urls)} sitemap URLs")


if __name__ == "__main__":
    sys.exit(main())
