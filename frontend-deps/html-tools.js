import {Parser, parse} from 'parse5';
import {parse as parseCSS, tokenize, tokenTypes} from 'css-tree';
import {parse as parseJS} from 'acorn';

const HTML_NS = 'http://www.w3.org/1999/xhtml';
const voidTags = new Set('area base br col embed hr img input link meta param source track wbr'.split(' '));
const optionalEnd = new Set('html head body li dt dd p rt rp optgroup option colgroup thead tbody tfoot tr td th'.split(' '));
const classicScript = /^(?:(?:application|text)\/(?:x-)?(?:java|ecma)script(?:1\.[0-5])?|text\/(?:jscript|livescript))$/;
const events = new Set((
  'abort animationcancel animationend animationiteration animationstart auxclick beforeinput beforematch beforeprint beforetoggle beforeunload ' +
  'begin blur cancel canplay canplaythrough change click close command contextlost contextmenu contextrestored copy cuechange cut dblclick ' +
  'drag dragend dragenter dragleave dragover dragstart drop durationchange emptied end ended error focus focusin focusout formdata ' +
  'gotpointercapture hashchange input invalid keydown keypress keyup languagechange load loadeddata loadedmetadata loadstart lostpointercapture ' +
  'message messageerror mousedown mouseenter mouseleave mousemove mouseout mouseover mouseup offline online pagehide pagereveal pageshow pageswap ' +
  'paste pause play playing pointercancel pointerdown pointerenter pointerleave pointermove pointerout pointerover pointerrawupdate pointerup popstate ' +
  'progress ratechange rejectionhandled repeat reset resize scroll scrollend securitypolicyviolation seeked seeking select selectionchange selectstart ' +
  'slotchange stalled storage submit suspend timeupdate toggle touchcancel touchend touchmove touchstart transitioncancel transitionend transitionrun ' +
  'transitionstart unhandledrejection unload volumechange waiting wheel afterprint'
).split(' '));

function documentParts(document) {
  const doctype = document.childNodes.find(node => node.nodeName === '#documentType');
  const html = document.childNodes.find(node => node.tagName === 'html');
  const head = html?.childNodes.find(node => node.tagName === 'head');
  const body = html?.childNodes.find(node => node.tagName === 'body');
  return {doctype, html, head, body};
}

export function previewOffset(source) {
  const {doctype, head} = documentParts(parse(source, {sourceCodeLocationInfo: true}));
  const headEnd = head?.sourceCodeLocation?.startTag?.endOffset;
  const doctypeEnd = doctype?.sourceCodeLocation?.endOffset;
  if (headEnd && source[headEnd - 1] === '>') return headEnd;
  if (doctypeEnd && source[doctypeEnd - 1] === '>') return doctypeEnd;
  return 0;
}

function position(source, offset) {
  const lines = source.slice(0, offset).split(/\r\n?|\n/);
  return {line: lines.length, column: lines.at(-1).length + 1};
}

function endsWithDelimiter(source, delimiter) {
  if (source.at(-1) !== delimiter) return false;
  let escapes = 0;
  for (let i = source.length - 2; i >= 0 && source[i] === '\\'; i--) escapes++;
  return escapes % 2 === 0;
}

function cssError(source, context) {
  // CSS parsers recover at EOF. Report unbalanced delimiters even when
  // the browser would synthesize a closing brace.
  const types = tokenTypes;
  const closing = new Map([
    [types.LeftCurlyBracket, types.RightCurlyBracket],
    [types.LeftSquareBracket, types.RightSquareBracket],
    [types.LeftParenthesis, types.RightParenthesis],
    [types.Function, types.RightParenthesis]
  ]);
  const stack = [];
  let error = null;
  tokenize(source, (type, start, end) => {
    if (error) return;
    if (closing.has(type)) stack.push({type: closing.get(type), start});
    else if (type === types.RightCurlyBracket || type === types.RightSquareBracket || type === types.RightParenthesis) {
      if (stack.pop()?.type !== type) error = {offset: start, message: 'Unexpected closing delimiter'};
    } else if (type === types.BadString || type === types.BadUrl) {
      error = {offset: start, message: 'Invalid string or URL'};
    } else if (type === types.String && (end - start < 2 || !endsWithDelimiter(source.slice(start, end), source[start]))) {
      error = {offset: start, message: 'Unclosed string'};
    } else if (type === types.Url && !endsWithDelimiter(source.slice(start, end), ')')) {
      error = {offset: start, message: 'Unclosed URL'};
    } else if (type === types.Comment && source.slice(end - 2, end) !== '*/') {
      error = {offset: start, message: 'Unclosed comment'};
    }
  });
  if (error) return error;
  if (stack.length) return {offset: stack.at(-1).start, message: 'Unclosed delimiter'};
  try {
    parseCSS(source, {context, onParseError: e => { error ??= e; }});
  } catch (e) {
    error = e;
  }
  return error;
}

function jsError(source, sourceType, handler = false) {
  try {
    parseJS(source, {ecmaVersion: 'latest', sourceType, allowReturnOutsideFunction: handler});
    return null;
  } catch (error) {
    return {offset: error.pos, message: error.message.replace(/ \(\d+:\d+\)$/, '')};
  }
}

function validateDocument(source) {
  const diagnostics = [];
  const report = (language, message, offset) => {
    if (diagnostics.length < 20) diagnostics.push({language, message, ...position(source, offset)});
  };
  const ends = [];
  const starts = [];
  const matchedEnds = new Set();
  class DocumentParser extends Parser {
    onStartTag(token) {
      if (['html', 'head', 'body'].includes(token.tagName)) starts.push(token.location);
      super.onStartTag(token);
    }
    onEndTag(token) {
      ends.push(token.location);
      this.closingTag = token;
      super.onEndTag(token);
      this.closingTag = null;
    }
    onItemPop(node, isTop) {
      // A table can contain an implied tbody or colgroup with an explicit
      // end tag. The parser has no start location to attach that tag to.
      if (!node.sourceCodeLocation && this.closingTag?.tagName === node.tagName) {
        matchedEnds.add(this.closingTag.location.startOffset);
      }
      super.onItemPop(node, isTop);
    }
  }
  const document = DocumentParser.parse(source, {
    sourceCodeLocationInfo: true,
    onParseError: e => report('HTML', e.code.replaceAll('-', ' '), e.startOffset)
  });
  const {doctype, html, head, body} = documentParts(document);
  if (!doctype || doctype.name !== 'html') report('HTML', 'Expected <!doctype html>', 0);
  const documentStarts = new Set();
  for (const [tag, node] of Object.entries({html, head, body})) {
    const start = node?.sourceCodeLocation?.startTag;
    if (start) documentStarts.add(start.startOffset);
    else report('HTML', 'Expected an explicit <' + tag + '> tag', node?.childNodes[0]?.sourceCodeLocation?.startOffset ?? 0);
  }
  for (const start of starts) {
    if (!documentStarts.has(start.startOffset)) report('HTML', 'Unexpected document tag', start.startOffset);
  }
  const nodes = [document];
  while (nodes.length) {
    const node = nodes.pop();
    for (const child of node.childNodes || []) nodes.push(child);
    if (node.content) nodes.push(node.content);
    const {startTag, endTag, attrs} = node.sourceCodeLocation || {};
    if (!startTag) continue;
    const tag = node.tagName;
    const foreign = node.namespaceURI !== HTML_NS;
    if (endTag) matchedEnds.add(endTag.startOffset);
    const selfClosed = foreign && /\/\s*>$/.test(source.slice(startTag.startOffset, startTag.endOffset));
    if (!endTag && !selfClosed && (foreign || (!voidTags.has(tag) && !optionalEnd.has(tag)))) {
      report('HTML', 'Missing closing tag for <' + tag + '>', startTag.startOffset);
    }
    const attributes = new Map(node.attrs.map(attr => [attr.name, attr.value]));
    const type = (attributes.get('type') || '').split(';')[0].trim().toLowerCase();
    let raw = endTag ? source.slice(startTag.endOffset, endTag.startOffset) : '';
    if (foreign) raw = raw.replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, (_, text) => '         ' + text + '   ');
    let language, error;
    if (tag === 'style' && (!type || type === 'text/css')) {
      language = 'CSS';
      error = cssError(raw, 'stylesheet');
    } else if (tag === 'script' && !attributes.has('src') && (!type || type === 'module' || classicScript.test(type))) {
      language = 'JavaScript';
      error = jsError(raw, type === 'module' ? 'module' : 'script');
    }
    if (error) report(language, error.message, startTag.endOffset + (error.offset ?? 0));
    for (const [name, value] of attributes) {
      if (name !== 'style' && !(name.startsWith('on') && events.has(name.slice(2)))) continue;
      error = name === 'style' ? cssError(value, 'declarationList') : jsError(value, 'script', true);
      // The parser gives attribute text with entities already decoded.
      // Anchor the diagnostic at the attribute in the original source.
      if (error) report(name === 'style' ? 'CSS' : 'JavaScript', error.message, attrs?.[name]?.startOffset ?? startTag.startOffset);
    }
  }
  for (const end of ends) {
    if (!matchedEnds.has(end.startOffset)) report('HTML', 'Closing tag has no matching opening tag', end.startOffset);
  }
  diagnostics.sort((a, b) => a.line - b.line || a.column - b.column);
  return diagnostics;
}

// Called by the server in a JavaScriptCore context with JSON data as an argument.
export function run(operation, input) {
  const {source, line} = JSON.parse(input);
  if (operation === 'validate') return JSON.stringify(validateDocument(source));
  const tokens = globalThis.markdownit().parse(source, {});
  const fences = tokens.filter(token => token.type === 'fence' && /^(?:html|htm)(?:\s|$)/i.test(token.info.trim()));
  return JSON.stringify(operation === 'fences' ? fences.map(token => token.map) : fences.find(token => token.map[0] === line)?.content ?? null);
}
