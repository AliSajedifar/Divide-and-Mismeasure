import { resolve } from 'node:path';
import readline from 'node:readline';
import { createRequire } from 'node:module';
const require = createRequire(process.argv[2] ? resolve(process.argv[2], 'package.json') : import.meta.url);
const { parse } = require('@babel/parser');
const version = 'javascript-babel-region-identifiers-v2';
const send = obj => process.stdout.write(JSON.stringify(obj) + '\n');
send({protocol:'baseline-lexical-v1', helper_version:version, runtime:process.version, babel:require('@babel/parser/package.json').version, state:'ready'});

function extract(text, profile) {
  if (!['MODULE','SCRIPT','COMMONJS'].includes(profile.parse_goal) || typeof profile.jsx !== 'boolean') throw Error('invalid_syntax_profile');
  const tree = parse(text, {sourceType:profile.parse_goal.toLowerCase(), errorRecovery:true, attachComment:false, locations:true, tokens:false, ranges:false, createImportExpressions:true, createParenthesizedExpressions:true, plugins:profile.jsx ? ['jsx'] : [], ...(profile.parse_goal==='MODULE'?{strictMode:true}:{})});
  const identifiers = [];
  function add(node) { identifiers.push({spelling:text.slice(node.start,node.end),decoded_name:node.name,start:node.start,end:node.end}); }
  function jsxName(node, member=false) {
    if (!node) return;
    if (node.type==='JSXIdentifier') { if(member || /^[A-Z]/u.test(node.name)) add(node); }
    else if(node.type==='JSXMemberExpression') {jsxName(node.object,true);jsxName(node.property,true);}
  }
  function visit(node) {
    if (!node || typeof node!=='object') return;
    if (Array.isArray(node)) {for(const value of node) visit(value);return;}
    if (node.type==='ImportDeclaration' || node.type==='JSXClosingElement' || node.type==='JSXText') return;
    if (node.type==='Identifier') {add(node);return;}
    if (node.type==='JSXIdentifier') return; // markup names/attribute names
    if (node.type==='JSXOpeningElement') {jsxName(node.name);visit(node.attributes);return;}
    for(const [key,value] of Object.entries(node)) if (!['loc','extra','comments','errors','tokens'].includes(key)) visit(value);
  }
  visit(tree.program);
  // Shorthand object keys and values can share a source span.
  const unique = [...new Map(identifiers.map(x=>[`${x.start}:${x.end}`,x])).values()];
  return {identifiers:unique,state:tree.errors.length?'partial':'complete',diagnostics:tree.errors.map(e=>e.message)};
}
const input = readline.createInterface({input:process.stdin,crlfDelay:Infinity});
for await (const line of input) {
  const r = JSON.parse(line);
  let out;
  try {out=extract(r.text,r.syntax_profile);} catch(e) {out={state:'unavailable',identifiers:[],diagnostics:[e.message]};}
  send({protocol:'baseline-lexical-v1',request_id:r.request_id,helper_version:version,coordinate_domain:'decoded_utf16',...out});
}
