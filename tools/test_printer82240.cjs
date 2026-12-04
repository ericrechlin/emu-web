/* GPL-2.0-or-later. Pure Node regression tests; no browser/build/ROM required. */
const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const {Printer82240} = require('../web/printer82240.js');
function columns(printer, y=0, length=5) {
  const {width,height,data}=printer.getBitmap();
  return Array.from({length},(_,x)=>{
    let bits=0;
    for(let bit=0;bit<8 && y+bit<height;bit++) if(data[((y+bit)*width+x)*4]===0) bits|=1<<bit;
    return bits;
  });
}

test('independent A/B letter A patterns, separators, opaque bitmap',()=>{
  const a=new Printer82240({model:'A',maxRows:8});a.write(65);
  const b=new Printer82240({maxRows:8});b.write(65);
  assert.deepEqual(columns(a),[0x7e,0x09,0x09,0x09,0x7e]);
  assert.deepEqual(columns(b),[0x7c,0x12,0x12,0x12,0x7c]);
  assert.equal(b.column,6);assert.equal(b.getText(),'A');
  const bitmap=b.getBitmap();assert.equal(bitmap.width,166);assert.equal(bitmap.height,8);
  for(let i=3;i<bitmap.data.length;i+=4) assert.equal(bitmap.data[i],255);
  bitmap.data.fill(0);assert.equal(b.getBitmap().data[3],255,'bitmap is detached');
});
test('graphics bytes are columns, bit zero is top, ESC/LF within graphics are literal',()=>{
  const p=new Printer82240({maxRows:16});p.writeBytes([27,4,1,128,27,10]);
  assert.deepEqual(columns(p,0,4),[1,128,27,10]);
  assert.equal(p.row,0);assert.equal(p.column,4);assert.equal(p.getText(),'');
  p.write(10);assert.equal(p.row,8);assert.equal(p.column,0);assert.equal(p.getText(),'\r\n');
});
test('double-width and underline include separator columns, graphics unaffected',()=>{
  const p=new Printer82240({maxRows:16});p.writeBytes([27,253,27,251,65]);
  assert.deepEqual(columns(p,0,12),[252,252,146,146,146,146,146,146,252,252,128,128]);
  assert.equal(p.column,12);p.writeBytes([4,27,1,1]);assert.deepEqual(columns(p,8,1),[1]);
});
test('charset switching changes pixels and Unicode, A stays Roman8',()=>{
  const p=new Printer82240({maxRows:32});p.write(128);
  assert.equal(p.getText(),'\u00a0');assert.deepEqual(columns(p),[0,0,0,0,0]);
  p.writeBytes([4,27,249,128]);assert.deepEqual(columns(p,8),[96,80,88,100,66]);
  assert.equal(p.getText(),'\u00a0\r\n\u2221');
  p.writeBytes([4,27,248,128]);assert.deepEqual(columns(p,16),[0,0,0,0,0]);
  const a=new Printer82240({model:'A',maxRows:8});a.writeBytes([27,249,128]);
  assert.equal(a.getText(),'\u00a0');assert.equal(a.ecma94,false);
});
test('character-set override survives reset and printer commands without changing prior rows',()=>{
  const p = new Printer82240({maxRows:32});
  p.charsetOverride = 'A';
  p.writeBytes([27,249,65,128,4]);
  assert.deepEqual(columns(p), [0x7e,0x09,0x09,0x09,0x7e]);
  assert.equal(p.getText(), 'A\u00a0\r\n');
  p.charsetOverride = 'B';
  p.writeBytes([27,255,27,248,128,4]);
  assert.deepEqual(columns(p,8), [96,80,88,100,66]);
  assert.equal(p.getText(), 'A\u00a0\r\n\u2221\r\n');
  p.charsetOverride = null;
  p.write(128);
  assert.equal(p.getText(), 'A\u00a0\r\n\u2221\r\n\u00a0');
});
test('reset keeps paper/head, clears modes; change paper clears everything',()=>{
  const p=new Printer82240({maxRows:16});p.writeBytes([27,253,27,251,27,249,65]);
  const image=p.getBitmap(),column=p.column;
  p.writeBytes([27,255]);assert.equal(p.column,column);assert.equal(p.getText(),'A');
  assert.equal(p.expanded,false);assert.equal(p.underlined,false);assert.equal(p.ecma94,false);
  assert.deepEqual(p.getBitmap(),image);
  p.clear();assert.equal(p.column,0);assert.equal(p.row,0);assert.equal(p.getText(),'');
  assert.equal(p.getBitmap().height,1);assert.deepEqual(columns(p),[0,0,0,0,0]);
});
test('24 normal characters fit a line; 25th wraps without clipping',()=>{
  const p=new Printer82240({maxRows:16});p.writeBytes(Array(24).fill(65));
  assert.equal(p.row,0);assert.equal(p.column,166);
  p.write(65);assert.equal(p.row,8);assert.equal(p.column,6);
  assert.deepEqual(columns(p,8),[124,18,18,18,124]);
});
test('both feeds advance 8 rows; other controls and undefined ESC commands ignored',()=>{
  const p=new Printer82240({maxRows:32});p.writeBytes([0,13,31,27,0,27,167,27,247]);
  assert.equal(p.column,0);assert.equal(p.getText(),'');
  p.writeBytes([4,10]);assert.equal(p.row,16);assert.equal(p.getText(),'\r\n\r\n');
});
test('paper boundary including mid-glyph wrap is safe, transcript is bounded',()=>{
  const p=new Printer82240({maxRows:8});p.writeBytes([27,166,...Array(166).fill(255)]);
  p.write(65);assert.equal(p.row,8);assert.equal(p.outOfPaper,true);
  const before=p.getBitmap();p.writeBytes(Array(10000).fill(65));
  assert.deepEqual(p.getBitmap(),before);assert.ok(p.getText().length<=32);assert.equal(p.textTruncated,true);
  p.writeBytes([27,255]);assert.equal(p.outOfPaper,true);
  p.clear();assert.equal(p.outOfPaper,false);assert.equal(p.textTruncated,false);
});
test('PBM packs black dots MSB first with zero padding at 166-pixel edge',()=>{
  const p=new Printer82240({maxRows:8});p.writeBytes([27,2,1,128]);
  const pbm=p.toPBM(),header=Buffer.from('P4\n166 8\n');
  assert.deepEqual(Buffer.from(pbm.slice(0,header.length)),header);
  assert.equal(pbm.length,header.length+21*8);
  assert.equal(pbm[header.length],128);assert.equal(pbm[header.length+7*21],64);
  for(let row=0;row<8;row++) assert.equal(pbm[header.length+row*21+20]&3,0);
});
test('self-test is finite and prints model identification plus battery text',()=>{
  for(const model of ['A','B']) {
    const p=new Printer82240({model,maxRows:256});p.writeBytes([27,254]);
    assert.ok(p.getText().endsWith((model==='A'?'D':'G')+'\r\n\r\nBAT: 5\r\n\r\n'));
    assert.ok(p.row>80);assert.equal(p.outOfPaper,false);assert.equal(p.status.graphicsRemaining,0);
  }
});
test('chunk boundaries do not reset pending escape or graphics',()=>{
  const bytes=[65,27,253,66,27,4,27,10,128,255,4,27,249,161];
  const a=new Printer82240({maxRows:32});a.writeBytes(bytes);
  const b=new Printer82240({maxRows:32});for(const byte of bytes)b.writeBytes([byte]);
  assert.deepEqual(a.getBitmap(),b.getBitmap());assert.equal(a.getText(),b.getText());assert.deepEqual(a.status,b.status);
});
test('invalid values and paper dimensions are rejected without mutation',()=>{
  for(const maxRows of [0,7,9,8193,Infinity,NaN]) assert.throws(()=>new Printer82240({maxRows}),RangeError);
  assert.throws(()=>new Printer82240({model:'C'}),RangeError);
  const p=new Printer82240({maxRows:8});p.write(27);const before=p.status;
  for(const byte of [-1,256,1.5,NaN,'65',null]) assert.throws(()=>p.write(byte),RangeError);
  assert.deepEqual(p.status,before);p.write(1);p.write(1);assert.deepEqual(columns(p,0,1),[1]);
});
test('every A/B/Roman8/ECMA glyph matches pinned upstream source table',()=>{
  const source=fs.readFileSync(path.join(__dirname,'../third_party/emu48android/app/src/main/java/org/emulator/calculator/PrinterSimulator.java'),'utf8');
  for(const [table,model,ecma] of [['sFontRoman8_A','A',false],['sFontRoman8_B','B',false],['sFontEcma94_B','B',true]]) {
    const block=source.slice(source.indexOf(table+' =')).split(';')[0];
    const values=[...block.matchAll(/0x([0-9a-f]+)/ig)].map(x=>parseInt(x[1],16));
    assert.equal(values.length,224*5);
    for(let byte=32;byte<256;byte++) {
      const p=new Printer82240({model,maxRows:8});if(ecma)p.writeBytes([27,249]);p.write(byte);
      assert.deepEqual(columns(p),values.slice((byte-32)*5,(byte-31)*5),`${table} ${byte}`);
    }
  }
});
