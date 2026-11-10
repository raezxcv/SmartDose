from pathlib import Path
import os, shutil, subprocess, tempfile
root=Path(__file__).resolve().parents[1]
source=(root/'SmartDose1.6.ino').read_text(encoding='utf8')
def function(signature):
 start=source.index(signature+' {'); brace=source.index('{',start); depth=1
 for end in range(brace+1,len(source)):
  depth+=(source[end]=='{')-(source[end]=='}')
  if depth==0:return source[start:end+1]+'\n'
 raise ValueError('Unclosed '+signature)
harness=r'''
struct String { const char *text; bool isEmpty() const{return !text || !text[0];} };
struct Outbox { int count; } localOutbox;
bool localAutomaticPaused=true, isOperationActive=false, carouselHomed=true, preferencesReady=true, localScheduleJournalHealthy=true;
String localPatientUid={"patient"};
struct Preferences { bool fail=false,stored=true; int putBool(const char*,bool value){if(fail)return 0;stored=value;return 1;} } localPreferences;
''' + function('bool persistAutomaticPause(bool paused)') + function('const char* resumeSchedulesAfterReview()') + r'''
extern "C" int run(){
 localAutomaticPaused=true;localPreferences.stored=true;localPreferences.fail=true;
 if(persistAutomaticPause(false) || !localAutomaticPaused || !localPreferences.stored)return 1;
 localPreferences.fail=false;carouselHomed=false;
 if(!resumeSchedulesAfterReview() || !localAutomaticPaused)return 2;
 carouselHomed=true;localOutbox.count=1;
 if(!resumeSchedulesAfterReview() || !localAutomaticPaused)return 3;
 localOutbox.count=0;isOperationActive=true;
 if(!resumeSchedulesAfterReview() || !localAutomaticPaused)return 4;
 isOperationActive=false;localPatientUid.text="";
 if(!resumeSchedulesAfterReview() || !localAutomaticPaused)return 5;
 localPatientUid.text="patient";localPreferences.fail=true;
 if(!resumeSchedulesAfterReview() || !localAutomaticPaused)return 6;
 localAutomaticPaused=false;
 if(!resumeSchedulesAfterReview() || !localAutomaticPaused)return 8;
 localPreferences.fail=false;localScheduleJournalHealthy=false;
 if(!resumeSchedulesAfterReview() || !localAutomaticPaused)return 9;
 localScheduleJournalHealthy=true;
 if(resumeSchedulesAfterReview() || localAutomaticPaused || localPreferences.stored)return 7;
 return 0;
}
'''
compiler=next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node=shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
with tempfile.TemporaryDirectory() as tmp:
 cpp=Path(tmp)/'resume.cpp'; wasm=Path(tmp)/'resume.wasm';cpp.write_text(harness,encoding='utf8')
 subprocess.run([str(compiler),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
 runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{let r=instance.exports.run();console.log('Resume gate simulation:',r?'failed case '+r:'passed');process.exit(r);})"
 subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
dispense=function('bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId)')
refill=function('bool executeRefillCycle(int slot, int quantity)')
assert 'wasAutomaticallyPaused' in dispense and 'if (!wasAutomaticallyPaused)' in dispense, 'Dispense must retain a prior pause'
assert 'persistAutomaticPause(!success)' not in refill, 'Refill must not clear a prior pause'
load_state=function('void loadWorkflowScheduleState()')
assert load_state.count('localScheduleJournalHealthy = false;') >= 2, 'Invalid or wrong-size journal must block resume'
request=function('void processHardwareRequest()')
assert 'localPatientUid != String(request.patientUid)' in request and 'resumeSchedulesAfterReview()' in request, 'Resume must check local ownership'
assert request.rfind('publishLocalSnapshot();') < request.rfind('xQueueSend(hardwareResultQueue'), 'Result ACK must follow updated snapshot publication'
cloud=function('void checkHardwareCommands()')
assert 'request.kind != HW_RESUME_SCHEDULES && !downloadCloudConfig' in cloud, 'Resume should not depend on compartment batch loading'
assert cloud.count('verifyHardwareAccess()') >= 2, 'Command must validate ownership before and after loading'
print('Pause preservation, journal health, owner and command gates passed')
