TARGET  := adc_uart
MCU     := stm8s103f3
BUILD   := build

CC      := sdcc
FLASH   := stm8flash
PROGGER := stlinkv2

SRCS    := main.c uart.c adc.c signal.c led.c
HDRS    := $(wildcard *.h)
OBJS    := $(SRCS:%.c=$(BUILD)/%.rel)

CFLAGS  := -mstm8 --std-c11 --opt-code-size --Werror
LDFLAGS := -mstm8 --out-fmt-ihx

.PHONY: all flash erase size clean

all: $(BUILD)/$(TARGET).ihx

$(BUILD):
	mkdir -p $(BUILD)

$(BUILD)/%.rel: %.c $(HDRS) | $(BUILD)
	$(CC) $(CFLAGS) -c $< -o $@

# main.rel must be linked first (interrupt vector table)
$(BUILD)/$(TARGET).ihx: $(OBJS)
	$(CC) $(LDFLAGS) $(OBJS) -o $@

flash: $(BUILD)/$(TARGET).ihx
	$(FLASH) -c $(PROGGER) -p $(MCU) -w $<

erase:
	$(FLASH) -c $(PROGGER) -p $(MCU) -u

size: $(BUILD)/$(TARGET).ihx
	@grep -E "^(CODE|DATA|INITIALIZED)" $(BUILD)/$(TARGET).map || true

clean:
	rm -rf $(BUILD)
