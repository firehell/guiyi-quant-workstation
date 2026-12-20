"""Keep the sealed 04/05 frames and 06 fields intact, add the separate 07 calibration tab."""
from html import escape

from scripts.research import subing_original_owner_review as old
from scripts.research import subing_original_transfer17_review as new

PAGE = new.PAGE.with_name('review.html')
PRIOR = 'f95e1944de889c18e297de17e60838019001ea28c4ab37c9e8ce4ed9d00e976d'
CALIBRATION = '34dfebc27ec6f87c23a4406f76bff596287a807640bd63393cdf4e7133a33983'


def build():
    previous = new.run.read(old.OUTPUT, PRIOR)
    extra = new.run.read(new.PAGE, CALIBRATION)
    if old.build() != previous or new.build() != extra:
        raise ValueError('OWNER17_PAGES')
    # Bind all edits to the reviewed parent template. The two old srcdoc strings are untouched.
    page = previous.decode()
    for before, after in (
        ('<button>④ 汇总</button>', '<button>④ 量档</button><button>⑤ 汇总</button>'),
        ('<main id="summary"', '<iframe id="extra" title="历史校准 07" hidden srcdoc="' +
         escape(extra.decode(), quote=True) + '"></iframe>\n<main id="summary"'),
        ("'原页已答过", "'已开放历史校准，只更改本根成交量。请到⑤汇总统一复制。',\n'原页已答过"),
        ("el('text').value=parts", """const extra=el('extra').contentDocument.getElementById('out').value;
 if(extra)parts.push(extra);
 el('text').value=parts"""),
        ("el('summary').hidden=i!==3;", "el('extra').hidden=i!==3;el('summary').hidden=i!==4;"),
        ('if(i===3){collect()', 'if(i===4){collect()'),
        ('④ 汇总', '⑤ 汇总'),
        (' ready=true;tabs', """ const extra=el('extra').contentDocument;
 if(!extra?.getElementById('out')){el('hint').textContent='批注07未加载，请使用原页面。';return}
 extra.querySelector('header a').hidden=true;
 extra.getElementById('copy').hidden=true;
 extra.querySelector('footer p').textContent='下方仅预览量档批注，请到⑤汇总统一复制。';
 ready=true;tabs"""),
    ):
        if page.count(before) != 1:
            raise ValueError('OWNER17_TEMPLATE')
        page = page.replace(before, after)
    return page.encode()


if __name__ == '__main__':
    print(new.run.seal(PAGE, build()))
