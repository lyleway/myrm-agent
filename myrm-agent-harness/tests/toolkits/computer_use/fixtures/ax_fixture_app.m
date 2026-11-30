// A window of labelled controls for the macOS AX invoke tests: stdin commands change it, stdout reports what happened.
//   stdin : "insert <title>" (a button before all others in the accessibility tree), "rename <old> <new>",
//           "remove <title>", "draft <text>" (the value of the untitled field), "quit"
//   stdout: "ready" once the window exists, "ok" after each command, "click <title>" and "toggle <title>" per action
#import <AppKit/AppKit.h>

@interface Fixture : NSObject <NSApplicationDelegate>
@property(strong) NSView *content;
@property(strong) NSWindow *window;
@property(strong) NSTextField *draft;
@end

@implementation Fixture

- (NSButton *)buttonTitled:(NSString *)title {
    NSButton *button = [NSButton buttonWithTitle:title target:self action:@selector(clicked:)];
    button.frame = NSMakeRect(12, 12, 120, 24);
    return button;
}

- (void)applicationDidFinishLaunching:(NSNotification *)note {
    self.content = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, 280, 420)];

    NSButton *archive = [self buttonTitled:@"Archive"];
    archive.enabled = NO;
    NSTextField *subject = [NSTextField textFieldWithString:@""];
    subject.accessibilityTitle = @"Subject";
    self.draft = [NSTextField textFieldWithString:@"draft"];
    NSSecureTextField *password = [[NSSecureTextField alloc] initWithFrame:NSMakeRect(0, 0, 160, 24)];
    password.accessibilityTitle = @"Password";
    NSButton *remember = [NSButton checkboxWithTitle:@"Remember" target:self action:@selector(toggled:)];
    NSArray<NSView *> *views = @[
        [self buttonTitled:@"Send"], [self buttonTitled:@"Cancel"], archive, [NSTextField labelWithString:@"Status"],
        subject, self.draft, password, remember
    ];
    CGFloat y = 380;
    for (NSView *view in views) {
        view.frame = NSMakeRect(12, y, 200, 24);
        y -= 32;
        [self.content addSubview:view];
    }

    // Off every display: the accessibility tree does not need pixels, and the user's screen stays untouched.
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(-20000, -20000, 280, 420)
                                              styleMask:NSWindowStyleMaskBorderless
                                                backing:NSBackingStoreBuffered
                                                  defer:NO];
    self.window.contentView = self.content;
    [self.window orderFrontRegardless];
    [NSThread detachNewThreadSelector:@selector(readCommands) toTarget:self withObject:nil];
    printf("ready\n");
}

- (void)clicked:(NSButton *)sender {
    printf("click %s\n", sender.title.UTF8String);
}

- (void)toggled:(NSButton *)sender {
    printf("toggle %s\n", sender.title.UTF8String);
}

- (NSButton *)buttonWithTitle:(NSString *)title {
    for (NSView *view in self.content.subviews) {
        if ([view isKindOfClass:NSButton.class] && [((NSButton *)view).title isEqualToString:title]) {
            return (NSButton *)view;
        }
    }
    return nil;
}

- (void)run:(NSArray<NSString *> *)words {
    NSString *command = words.firstObject;
    if ([command isEqualToString:@"insert"]) {
        [self.content addSubview:[self buttonTitled:words[1]] positioned:NSWindowBelow
                      relativeTo:self.content.subviews.firstObject];
    } else if ([command isEqualToString:@"rename"]) {
        [self buttonWithTitle:words[1]].title = words[2];
    } else if ([command isEqualToString:@"remove"]) {
        [[self buttonWithTitle:words[1]] removeFromSuperview];
    } else if ([command isEqualToString:@"draft"]) {
        self.draft.stringValue = words[1];
    } else if ([command isEqualToString:@"quit"]) {
        [NSApp terminate:nil];
    }
}

- (void)readCommands {
    char line[512];
    while (fgets(line, sizeof line, stdin)) {
        NSString *text = [[NSString stringWithUTF8String:line] stringByTrimmingCharactersInSet:NSCharacterSet.newlineCharacterSet];
        NSArray<NSString *> *words = [text componentsSeparatedByString:@" "];
        dispatch_sync(dispatch_get_main_queue(), ^{ [self run:words]; });
        printf("ok\n");
    }
    dispatch_async(dispatch_get_main_queue(), ^{ [NSApp terminate:nil]; });
}

@end

int main(void) {
    @autoreleasepool {
        setvbuf(stdout, NULL, _IOLBF, 0);
        NSApplication *app = NSApplication.sharedApplication;
        app.activationPolicy = NSApplicationActivationPolicyAccessory;
        Fixture *fixture = [Fixture new];
        app.delegate = fixture;
        [app run];
    }
    return 0;
}
