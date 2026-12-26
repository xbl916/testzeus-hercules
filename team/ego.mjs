import readline from 'node:readline'
import {createSnapshotApi} from './vendor/ego-linux/src/snapshot.mjs'
import {__testing, click, fill, snapshotRaw} from './vendor/ego-browser/dist/out/index.js'

// One run, one Playwright CDP session. No debugging port or tab selection.
const lines=readline.createInterface({input:process.stdin})[Symbol.asyncIterator]()
const read=async()=>JSON.parse((await lines.next()).value)
const write=x=>process.stdout.write(JSON.stringify(x)+'\n')
async function call(method, params={}) {
  if(method==='Target.attachToTarget')return {sessionId:'bound'}
  write({method,params})
  const res=await read()
  if(res.error)throw Error(res.error)
  return res.result
}
globalThis.ego=createSnapshotApi({call,attachedHint:()=>'bound'}, {})
__testing.setOverrides({cdpOverride:call})
try {
  const {op,ref,value}=await read()
  const snap=await snapshotRaw({includeStableLocator:false})
  if(op==='snapshot')write({done:snap.content})
  else {
    if(!snap.refs.some(r=>r.backendNodeId===ref))throw Error('Ego target is absent or stale')
    if(op==='click')await click('@'+ref)
    else if(op==='fill')await fill('@'+ref,value)
    else throw Error('unknown operation')
    write({done:true})
  }
} catch(e){write({failure:String(e)})}
