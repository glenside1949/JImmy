const { chromium } = require('playwright'); const fs=require('fs');
const B='http://127.0.0.1:8765'; const codes=JSON.parse(fs.readFileSync('codes.json'));
const U=c=>'https://jimmy.glensideauto.com/t/'+codes[c];
const J='Jimmy at Glenside Auto Sales: ';
const convos={
 v_morning:[['them',J+'6 items on your Glenside Auto Sales list today, 3 need attention.\n'+U('Keystone Collision')+'\nYou can also reply by text. Reply STOP to opt out.']],
 v_approved:[['them',J+'approved, $780 for BodyShop on 2019 Honda Accord, stock 254901, VIN ..254901. Please start. Due Mon 12/21. When finished, text COMPLETED photos. Any change to the work needs approval first. Reply STOP to opt out.']],
 v_reply:[['them',J+'2018 Ford Escape, stock 254903, VIN ..254903 (BodyShop) is due back from you Wed 12/16. Still on track? Reply YES or a new date and reason.'],['me','254903 yes on track'],['them',J+'thanks, got it:\n- 2018 Ford Escape, stock 254903, VIN ..254903: on track for Wed 12/16']],
 s_morning:[['them',J+'3 items on your list today, 1 needs attention.\n'+U('Dee Detail')]],
 s_movetext:[['me','Move 254903 to Keystone Collision'],['them',J+'Moved stock 254903 to Keystone Collision. Saved with your name.']],
 s_helptext:[['me','Help how do I ask a teammate for something?'],['them',"Jimmy: At the bottom of your to-do page, open Ask someone on the team, pick the person, type what you need, add a stock number if it's about a car, set the due date and tap Send. On a car page you can also write a note and tag them with @name. It goes to #1 on their list, and the answer comes back to you."]],
};
(async()=>{const b=await chromium.launch();const ctx=await b.newContext({viewport:{width:390,height:844},deviceScaleFactor:2});const p=await ctx.newPage();
const meta=JSON.parse(fs.readFileSync('meta.json'));
for(const [k,v] of Object.entries(convos)){await fetch(B+'/preview/phone/'+k,{method:'POST',body:JSON.stringify(v)});await p.goto(B+'/preview/phone/'+k);
await p.screenshot({path:`shots/${k}.png`});meta[k]={boxes:[],focus:0,height:844};}
fs.writeFileSync('meta.json',JSON.stringify(meta,null,1));await b.close();})();
