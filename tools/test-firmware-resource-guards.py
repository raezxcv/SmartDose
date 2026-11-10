from pathlib import Path
import importlib.util,sys,unittest
root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('guard_parser',root/'tools/test-firmware-local.py')
p=importlib.util.module_from_spec(spec);sys.modules[spec.name]=p;spec.loader.exec_module(p)
class GuardTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.source=(root/'SmartDose.ino').read_text(encoding='utf-8-sig');cls.funcs=p.functions_for(p.tokens_for(cls.source))
 def body(self,name):
  f=self.funcs[name];return self.source[f.name_offset:f.brace_end+1]
 def test_mutex_and_clock(self):
  self.assertTrue('SemaphoreHandle_t i2cMutex' in self.source)
  self.assertIn('Wire.setClock(100000)',self.body('setup'))
  for n in ['lcdConnectionReady','serviceLcdRecovery','writeLcdLine','readRtcEpoch']:
   self.assertIn('i2cTryLock()',self.body(n),n)
   self.assertIn('i2cUnlock()',self.body(n),n)
 def test_active_motion_does_not_call_lcd_library(self):
  for n in ['executeDispenseCycle','processHardwareRequest','homeCarousel','moveToSlot']:
   self.assertNotIn('lcd.',self.body(n),n)
  self.assertIn('isOperationActive',self.body('updateLCDDisplay'))
 def test_lcd_runtime_writes_check_each_i2c_transaction(self):
  self.assertIn('lcdWriteCheckedNibble', self.body('writeLcdLine'))
  self.assertIn('Wire.endTransmission()', self.body('lcdWriteCheckedNibble'))
  self.assertNotIn('lcd.print(', self.body('writeLcdLine'))
 def test_yield_and_minimal_interrupt(self):
  self.assertIn('vTaskDelay',self.body('waitForLocalHardware'))
  self.assertNotIn('delay(',self.body('waitForLocalHardware'))
  interrupt=self.body('onPillDrop')
  for text in ['lcd.','Wire.','Serial.','xSemaphore','delay(']:self.assertNotIn(text,interrupt)
 def test_network_motion_gate(self):
  self.assertTrue('SemaphoreHandle_t motionNetworkMutex' in self.source)
  self.assertIn('MotionNetworkGuard',self.body('executeDispenseCycle'))
  self.assertIn('tryBeginNetwork()',self.body('beginTlsRequest'))
  self.assertIn('endNetworkRequest(http)',self.source)
  self.assertEqual(self.source.count('http.end();'),1)
if __name__=='__main__':unittest.main()
