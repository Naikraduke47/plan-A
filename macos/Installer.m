// Universal native entry point. All setup work runs as the signed-in user.
#import <Cocoa/Cocoa.h>

int main(void) {
    @autoreleasepool {
        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        [app activateIgnoringOtherApps:YES];
        NSAlert *prompt = [NSAlert new];
        prompt.messageText = @"ติดตั้ง NONG ZUUS บน Mac";
        prompt.informativeText = @"โปรดออกจากบอทก่อนติดตั้ง ต้องใช้ Python 3.11–3.14 และ MetaTrader 5 จาก MetaQuotes\n\nโปรแกรมจะดาวน์โหลดส่วนประกอบ สร้างไอคอนบน Desktop และใน Applications ของคุณ และเปิดแผงตั้งค่าโดยยังไม่เริ่มเทรด";
        [prompt addButtonWithTitle:@"ติดตั้ง"];
        [prompt addButtonWithTitle:@"ยกเลิก"];
        if ([prompt runModal] != NSAlertFirstButtonReturn) return 0;
        NSString *script = [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"source/ติดตั้ง Mac.command"];
        for (;;) {
            NSTask *task = [NSTask new];
            task.executableURL = [NSURL fileURLWithPath:@"/bin/zsh"];
            task.arguments = @[script, @"--bundle"];
            NSAlert *wait = [NSAlert new];
            wait.messageText = @"กำลังติดตั้ง NONG ZUUS…";
            wait.informativeText = @"กรุณารอให้ตรวจส่วนประกอบและสร้างไอคอนเสร็จ";
            [wait addButtonWithTitle:@"กำลังทำงาน"].enabled = NO;
            [wait.window center];
            [wait.window makeKeyAndOrderFront:nil];
            NSError *error = nil;
            BOOL launched = [task launchAndReturnError:&error];
            while (launched && task.running)
                [[NSRunLoop currentRunLoop] runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.1]];
            [wait.window orderOut:nil];
            int code = launched ? task.terminationStatus : -1;
            if (code == 0) {
                NSString *path = [NSHomeDirectory() stringByAppendingPathComponent:@"Desktop/NONG ZUUS.app"];
                if ([NSWorkspace.sharedWorkspace openURL:[NSURL fileURLWithPath:path]]) return 0;
            }
            NSAlert *result = [NSAlert new];
            result.messageText = code ? @"ยังติดตั้งไม่สำเร็จ" : @"ติดตั้งแล้ว กรุณาเปิด NONG ZUUS ที่ Desktop";
            NSDictionary *reasons = @{@20:@"ติดตั้ง Python 3.11–3.14 จากหน้าที่เปิดให้ แล้วกลับมากดตรวจซ้ำ",
                                      @21:@"ติดตั้ง MetaTrader 5 ใน Applications แล้วเปิดครั้งแรก",
                                      @22:@"รอ MetaTrader 5 เตรียม Wine เสร็จ แล้วกลับมากดตรวจซ้ำ",
                                      @24:@"ต้องใช้ macOS 13 ขึ้นไป และ Rosetta บน Apple Silicon",
                                      @23:@"กรุณาออกจาก NONG ZUUS ตรวจพอร์ต 8765 และ 4040 และสิทธิ์เข้าถึง Desktop"};
            result.informativeText = reasons[@(code)] ?: (code ? @"ตรวจอินเทอร์เน็ต สิทธิ์เข้าถึง Desktop และการติดตั้ง MT5 แล้วลองใหม่" : @"");
            if (code >= 20 && code <= 25) {
                [result addButtonWithTitle:@"ตรวจซ้ำและติดตั้งต่อ"];
                [result addButtonWithTitle:@"ออก"];
                if ([result runModal] == NSAlertFirstButtonReturn) continue;
            } else {
                [result runModal];
            }
            return code;
        }
    }
}
