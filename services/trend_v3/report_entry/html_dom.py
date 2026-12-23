"""Small HTML DOM using Python's HTML parser; no string nesting substitutions."""
from html.parser import HTMLParser
from html import escape, unescape
from copy import deepcopy

VOID = set('area base br col embed hr img input link meta param source track wbr'.split())
class Node:
    def __init__(self, tag='', attrs=(), children=None):
        self.tag, self.attrs, self.children = tag, dict(attrs), children or []
        self.parent = None
    def has(self, cls):
        return cls in (self.attrs.get('class') or '').split()
    def all(self, tag=None, cls=None):
        found=[]
        for child in self.children:
            if isinstance(child,Node):
                if (tag is None or child.tag == tag) and (cls is None or child.has(cls)):
                    found.append(child)
                found.extend(child.all(tag,cls))
        return found
    def text(self):
        return unescape(''.join(c.text() if isinstance(c,Node) else c for c in self.children))
    def html(self):
        content=''.join(c.html() if isinstance(c,Node) else c for c in self.children)
        if not self.tag:return content
        attrs=''.join(' '+k+(('="'+escape(str(v),quote=True)+'"') if v is not None else '') for k,v in self.attrs.items())
        return '<'+self.tag+attrs+'>'+content+('' if self.tag in VOID else '</'+self.tag+'>')
    def remove(self):
        if self.parent:self.parent.children.remove(self)
    def add(self,node):
        if isinstance(node,Node):node.parent=self
        self.children.append(node)
        return node

def element(tag, cls='', text=None):
    n=Node(tag, {'class':cls} if cls else {})
    if text is not None:n.add(escape(str(text)))
    return n

class Parser(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=False)
        self.root=Node();self.stack=[self.root];self.feed(html)
    def handle_starttag(self,tag,attrs):
        n=self.stack[-1].add(Node(tag,attrs))
        if tag not in VOID:self.stack.append(n)
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in VOID:self.stack.pop()
    def handle_endtag(self,tag):
        for i in range(len(self.stack)-1,0,-1):
            if self.stack[i].tag==tag:
                del self.stack[i:];break
    def handle_data(self,data):self.stack[-1].add(data)
    def handle_entityref(self,name):self.stack[-1].add('&'+name+';')
    def handle_charref(self,name):self.stack[-1].add('&#'+name+';')
    def handle_decl(self,decl):self.stack[-1].add('<!'+decl+'>')
    def handle_comment(self,data):self.stack[-1].add('<!--'+data+'-->')


def slots(html):
    root=Parser(html).root;out=[]
    for group in root.all('details','class-row'):
        name=group.all(cls='class-name')[0].text().strip()
        parent=group.parent
        while parent and not (parent.tag=='section' and parent.attrs.get('id') in ('long','short')):
            parent=parent.parent
        direction=parent.attrs['id'] if parent else None
        for section in group.all(cls='asset-group'):
            headings=section.all('h3')
            title=headings[0].text() if headings else ''
            for card in section.all('li','reader-card'):
                heading=card.all('h4','reader-name')[0]
                code=unescape(''.join(x for x in heading.children if isinstance(x,str))).strip()
                labels=heading.all('span')
                namepart=labels[0].text().removeprefix('·').strip() if labels else ''
                out.append(dict(group=name,section=title,code=code,name=namepart,direction=direction))
    return root,out
